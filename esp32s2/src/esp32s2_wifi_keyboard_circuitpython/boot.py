# boot.py - 在 USB 连接前配置 HID 设备
# 启用标准键盘 + 鼠标；保留 CIRCUITPY 磁盘与串口。
import usb_hid
usb_hid.enable((usb_hid.Device.KEYBOARD, usb_hid.Device.MOUSE))
