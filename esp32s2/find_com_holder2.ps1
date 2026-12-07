# find_com_holder2.ps1  -- read-only: which process holds a handle to a COM-port device object
# Determines the "File" object-type index on this machine, then scans all File handles of every process.
param([string]$Needle = "Serial")
$src = @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

public static class HandleFinder2 {
    // x64 SYSTEM_HANDLE_TABLE_ENTRY_INFO (40 bytes): HandleValue is pointer-sized
    [StructLayout(LayoutKind.Sequential)]
    public struct ENTRY {
        public IntPtr Object;
        public IntPtr UniqueProcessId;
        public IntPtr HandleValue;
        public uint GrantedAccess;
        public ushort CreatorBackTraceIndex;
        public ushort ObjectTypeIndex;
        public ushort HandleAttributes;
        public ushort Reserved;
        public uint ObjectEntryIndex;   // _INFO_EX tail; total size stays 40 bytes
    }
    [DllImport("ntdll.dll")] public static extern int NtQuerySystemInformation(int cls, IntPtr info, int size, out int len);
    [DllImport("kernel32.dll", SetLastError=true)] public static extern IntPtr OpenProcess(uint access, bool inherit, int pid);
    [DllImport("kernel32.dll")] public static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll")] public static extern bool CloseHandle(IntPtr h);
    [DllImport("ntdll.dll")] public static extern int NtQueryObject(IntPtr handle, int cls, IntPtr buf, int len, out int returnLen);
    [DllImport("ntdll.dll")] public static extern int NtDuplicateObject(IntPtr srcProc, IntPtr srcHandle, IntPtr dstProc, out IntPtr dstHandle, uint access, uint attrs, int options);
    [DllImport("kernel32.dll", SetLastError=true, CharSet=CharSet.Unicode)]
    public static extern IntPtr CreateFile(string name, uint access, uint share, IntPtr sa, uint disp, uint flags, IntPtr template);

    // ObjectNameInformation -> UNICODE_STRING { USHORT Length; USHORT MaximumLength; [pad 4 on x64] PWSTR Buffer }
    static string QueryName(IntPtr h) {
        IntPtr buf = Marshal.AllocHGlobal(0x400);
        try {
            int rl;
            int st = NtQueryObject(h, 1, buf, 0x400, out rl);
            if (st != 0) return null;
            ushort len = (ushort)Marshal.ReadInt16(buf, 0);
            IntPtr p = Marshal.ReadIntPtr(buf, 8);
            if (len == 0 || p == IntPtr.Zero) return "";
            return Marshal.PtrToStringUni(p, len / 2);
        } finally { Marshal.FreeHGlobal(buf); }
    }

    public static IntPtr _buf;
    public static IntPtr _entries;
    public static int _count;
    public static int _esz;
    public static int _size;

    public static int _status;
    public static int _len;

    static void Snap() {
        _esz = Marshal.SizeOf(typeof(ENTRY));
        int size = 0x400000;
        IntPtr buf = Marshal.AllocHGlobal(size);
        int len;
        int status;
        // class 64 = SystemExtendedHandleInformation: header { ULONG64 NumberOfHandles; ULONG64 Reserved } then 40-byte entries
        while ((status = NtQuerySystemInformation(64, buf, size, out len)) == unchecked((int)0xC0000004)) {
            size *= 2;
            IntPtr nb = Marshal.ReAllocHGlobal(buf, (IntPtr)size);
            buf = nb;
        }
        _status = status; _len = len; _size = size;
        int count = (int)Marshal.ReadInt64(buf, 0);
        // guard: never read past the allocation
        if (16 + (long)count * _esz > size) count = (size - 16) / _esz;
        _count = count;
        _buf = buf;
        _entries = new IntPtr(buf.ToInt64() + 16);
    }

    static ENTRY At(int i) { return (ENTRY)Marshal.PtrToStructure(new IntPtr(_entries.ToInt64() + i * _esz), typeof(ENTRY)); }

    public static string[] Find(string needle, out string info) {
        var results = new List<string>();
        int curPid = System.Diagnostics.Process.GetCurrentProcess().Id;
        string tmp = System.IO.Path.GetTempFileName();
        IntPtr fh = CreateFile(tmp, 0x80000000, 0x7, IntPtr.Zero, 3, 0x80, IntPtr.Zero);
        Snap();
        ushort fileType = 0;
        for (int i = 0; i < _count; i++) {
            ENTRY e = At(i);
            if (e.UniqueProcessId.ToInt64() == curPid && e.HandleValue == fh) { fileType = e.ObjectTypeIndex; break; }
        }
        CloseHandle(fh); try { System.IO.File.Delete(tmp); } catch {}
        int scanned = 0, dupFail = 0, openFail = 0, timeouts = 0, named = 0;
        var openFailPids = new Dictionary<long, string>();
        IntPtr me = GetCurrentProcess();
        for (int i = 0; i < _count; i++) {
            ENTRY e = At(i);
            long pid = e.UniqueProcessId.ToInt64();
            if (pid == curPid || e.ObjectTypeIndex != fileType) continue;
            scanned++;
            IntPtr proc = OpenProcess(0x0040, false, (int)pid);
            if (proc == IntPtr.Zero) { openFail++; if (!openFailPids.ContainsKey(pid)) { string pn; try { pn = System.Diagnostics.Process.GetProcessById((int)pid).ProcessName; } catch { pn = "?"; } openFailPids[pid] = pn; } continue; }
            IntPtr dup;
            int st = NtDuplicateObject(proc, e.HandleValue, me, out dup, 0, 0, 0x00000002);
            CloseHandle(proc);
            if (st != 0 || dup == IntPtr.Zero) { dupFail++; continue; }
            string name = null;
            var t = new Thread(delegate() { name = QueryName(dup); });
            t.Start();
            if (!t.Join(300)) { timeouts++; CloseHandle(dup); continue; }
            CloseHandle(dup);
            if (name == null || name.Length == 0) continue;
            named++;
            if (name.IndexOf(needle, StringComparison.OrdinalIgnoreCase) >= 0) {
                string pname; try { pname = System.Diagnostics.Process.GetProcessById((int)pid).ProcessName; } catch { pname = "?"; }
                results.Add("pid=" + pid + " (" + pname + ") handle=0x" + e.HandleValue.ToInt64().ToString("x") + " access=0x" + e.GrantedAccess.ToString("x") + " -> " + name);
            }
        }
        Marshal.FreeHGlobal(_buf);
        var sb = new StringBuilder();
        sb.Append("status=0x" + _status.ToString("x") + " len=" + _len + " fileTypeIndex=" + fileType + " entrySize=" + _esz + " count=" + _count + " bufSize=" + _size + " scanned=" + scanned + " named=" + named + " dupFail=" + dupFail + " openFail=" + openFail + " timeouts=" + timeouts + " openFailPids=" + openFailPids.Count);
        info = sb.ToString();
        return results.ToArray();
    }
}
"@
Add-Type -TypeDefinition $src -Language CSharp
$info = ""
"--- handles (File type, all processes) whose name contains '$Needle' ---"
[HandleFinder2]::Find($Needle, [ref]$info) | ForEach-Object { $_ }
"--- info: $info ---"
