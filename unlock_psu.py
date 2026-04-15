"""
KUAIQU PSU - Emergency Unlock Script
Rulează asta când software-ul se blochează și nu mai poți porni conexiunea.
Trimite comanda de release (0x0000=0) și deblocheaza panoul frontal.

Utilizare:
  python unlock_psu.py
  python unlock_psu.py --port COM7
"""
import struct, serial, argparse, time, sys

def crc16(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc

def write_reg(port, slave, addr, val):
    frame = struct.pack('>BBHH', slave, 0x06, addr, val)
    frame += struct.pack('<H', crc16(frame))
    port.write(frame)
    time.sleep(0.1)
    resp = port.read(8)
    return len(resp) == 8

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', default='COM7')
    parser.add_argument('--slave', type=int, default=1)
    args = parser.parse_args()

    print(f"[*] Connecting to {args.port}...")
    try:
        p = serial.Serial(args.port, 9600, timeout=0.5)
        print(f"[*] Sending UNLOCK (0x0000 = 0)...")
        if write_reg(p, args.slave, 0x0000, 0):
            print("[✓] PSU unlocked! Panoul frontal este din nou activ.")
        else:
            print("[!] No response - PSU may already be unlocked.")
        p.close()
    except serial.SerialException as e:
        print(f"[!] Error: {e}")
        print("[!] Incearca sa inchizi orice alt program care foloseste portul COM.")
        sys.exit(1)
