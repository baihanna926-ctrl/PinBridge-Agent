# Case 2 关键器件手册极限参数摘录

## 1. ESP32-S3-WROOM-1-N16R8 (LCSC C2913202)
- VDD: 3.0V ~ 3.6V (Typ 3.3V)，Wi-Fi TX 瞬态峰值电流需求 >= 500mA
- IO 绝对最大耐压: VDD + 0.3V = 3.6V（**全引脚非 5V 容忍！严禁直接上拉至 5V**）
- Octal PSRAM 保留引脚: **GPIO35 (Pin28), GPIO36 (Pin29), GPIO37 (Pin30)** 已被内部 8MB Octal PSRAM 占用，禁止复用作外设 IO
- Strapping 引脚: GPIO0, GPIO3, GPIO45, GPIO46

## 2. ME6211C33M5G-N (LCSC C82942, SOT-23-5)
- VIN Max: 6.0V, VOUT: 3.3V, IOUT Max: 500mA, Vdrop: 120mV @ 100mA
- 热阻 θJA: 220 °C/W (SOT-23-5), 最大结温 TJ_max: 150 °C
- 5V -> 3.3V @ 500mA 功耗 Pd = 0.85W，估算结温 TJ = 25 + 0.85 * 220 = **212.0 °C > 150 °C**（25°C 环境安全上限 267.4mA）
