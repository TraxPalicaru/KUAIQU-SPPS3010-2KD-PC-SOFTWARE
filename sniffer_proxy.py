"""
Serial Port Proxy / Protocol Sniffer pentru KUAIQU 2X PSU
----------------------------------------------------------
Cum funcționează:
1. Instalează com0com (https://sourceforge.net/projects/com0com/)
2. Creează o pereche virtuală, ex: COM8 <-> COM9
3. Setează software-ul original să folosească COM8
4. Rulează acest script cu: python sniffer_proxy.py --real COM3 --fake COM9 --log capture.txt
5. Folosește originalul 5 minute, apasă toate butoanele
6. Iese (Ctrl+C) - capture.txt va conține protocolul complet

Alternativ (mai simplu): USBPcap + Wireshark -> filtrează pe USB serial
"""
import serial, threading, time, argparse, sys
from datetime import datetime

def log_msg(direction, data, log_file):
    ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
    hex_str = ' '.join(f'{b:02X}' for b in data)
    line = f"[{ts}] {direction}: {hex_str}"
    print(line)
    if log_file:
        log_file.write(line + '\n')
        log_file.flush()

def proxy_thread(src, dst, direction, log_file):
    while True:
        try:
            data = src.read(src.in_waiting or 1)
            if data:
                log_msg(direction, data, log_file)
                dst.write(data)
        except Exception as e:
            print(f"Error {direction}: {e}")
            break

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--real', default='COM3', help='COM real al sursei (ex: COM3)')
    parser.add_argument('--fake', default='COM9', help='COM virtual catre original app (ex: COM9)')
    parser.add_argument('--baud', default=9600, type=int)
    parser.add_argument('--log', default='protocol_capture.txt')
    args = parser.parse_args()

    print(f"[*] Deschid COM real: {args.real} la {args.baud} baud")
    real_port = serial.Serial(args.real, args.baud, timeout=0.1)
    print(f"[*] Deschid COM virtual: {args.fake}")
    fake_port = serial.Serial(args.fake, args.baud, timeout=0.1)
    
    log_file = open(args.log, 'w') if args.log else None
    print(f"[*] Proxy activ! Loghez in {args.log}")
    print("[*] Porneste software-ul original -> conecteaza-l la", args.fake)
    print("[*] Ctrl+C pentru stop\n")

    t1 = threading.Thread(target=proxy_thread, args=(fake_port, real_port, 'PC->PSU', log_file), daemon=True)
    t2 = threading.Thread(target=proxy_thread, args=(real_port, fake_port, 'PSU->PC', log_file), daemon=True)
    t1.start(); t2.start()
    
    try:
        while True: time.sleep(1)
    except KeyboardInterrupt:
        print("\n[*] Stop. Analizeaza protocol_capture.txt")
        if log_file: log_file.close()
        real_port.close(); fake_port.close()

if __name__ == '__main__':
    main()
