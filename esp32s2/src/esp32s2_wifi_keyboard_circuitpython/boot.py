# boot.py - 在 USB 连接前配置 HID 设备
# 键盘 + 标准鼠标（4 字节 [btn,dx,dy,wheel]），保留 CIRCUITPY 磁盘与串口。
# 注意：曾尝试自定义 5 字节鼠标（AC Pan 横向滚轮），但 N1 主机无法识别该
# 混合描述符，导致整个鼠标失效，故回退。横向滚轮接口保留但不再发送。
import usb_hid
usb_hid.enable((usb_hid.Device.KEYBOARD, usb_hid.Device.MOUSE))
