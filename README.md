# KUAIQU Dual Channel PSU Controller

Modern Python replacement for the stock Chinese software.

## Protocol (reverse engineered from USB capture)
- **Modbus RTU**, RS485, **9600 baud, 8N1**, Slave addr 1
- CH1 write: FC0x10 → addr 0x0101, [0, V_mV, 0, A_mA]
- CH1 read:  FC0x03 → addr 0x0105, 4 regs
- CH2 write: FC0x10 → addr 0x010B, [0, V_mV, 0, A_mA]  
- CH2 read:  FC0x03 → addr 0x010F, 4 regs
- Units: Voltage in mV, Current in mA

## Install
```
pip install PyQt6 pyserial
python main_app.py
```

## Build EXE
```
build_exe.bat
```

## TODO
- [ ] Find OUTPUT ON/OFF register (needs more capture with output toggle)
- [ ] Find OVP/OCP registers
- [ ] Find Series/Parallel mode register
- [ ] Virtual camera overlay (pyvirtualcam)
