"""
KUAIQU Dual Channel PSU — Protocol v4.8
FIXES:
  - BUG1: self.mode updated in _exec_cmd (mode switch now correct)
  - BUG2: disconnect() non-blocking — poll thread exits cleanly
  - BUG3: serial timeout 0.15s (was 0.25) + READ via threading.Event watchdog
  - BUG4: on_update only emitted after successful read
  - BUG5: serial port protected by RLock
  - NEW: reads PSU mode register on connect → correct mode from start
  - NEW: auto-INDEP sends correct self.mode = MODE_INDEP immediately
"""
import struct, threading, time, logging, os, traceback, queue, sys
from logging.handlers import QueueHandler, QueueListener
from dataclasses import dataclass, field
from typing import Optional, Callable

try:
    import serial, serial.tools.list_ports
    SERIAL_AVAILABLE = True
except ImportError:
    SERIAL_AVAILABLE = False

# ── Logging ───────────────────────────────────────────────────────────────────
# Log path: langa .exe in productie, langa .py in development
if getattr(sys, "frozen", False):
    # PyInstaller EXE — log langa fisierul executabil
    LOG_PATH = os.path.join(os.path.dirname(sys.executable), "psu_log.txt")
else:
    # Script Python normal
    LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "psu_log.txt")
for h in logging.getLogger().handlers[:]: logging.getLogger().removeHandler(h)
# File handler: full DEBUG detail
_fh = logging.FileHandler(LOG_PATH, encoding="utf-8", delay=True)
_fh.setLevel(logging.DEBUG)
_fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)-8s] %(message)s"))
# Console handler: WARNING+ only
_sh = logging.StreamHandler()
_sh.setLevel(logging.INFO)   # INFO+ visible in console — all commands shown
_sh.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
# ASYNC logging queue — prevents I/O from blocking poll thread on Windows
_log_queue = queue.Queue(maxsize=1000)
_queue_handler = QueueHandler(_log_queue)
_queue_listener = QueueListener(_log_queue, _fh, _sh, respect_handler_level=True)
_queue_listener.start()
logging.getLogger().addHandler(_queue_handler)
logging.getLogger().setLevel(logging.DEBUG)
logger = logging.getLogger("PSU")

MODE_INDEP=0; MODE_SER=2; MODE_PAR=1
MODE_NAMES={0:"INDEP", 2:"SER", 1:"PAR"}
MODE_MAGIC=0x86A0
SERIAL_TIMEOUT = 0.15  # shorter timeout → less blocking on Windows USB-Serial issues

class R:
    REMOTE=0x0000; MODE=0x0100
    V_SET1=0x0101; A_SET1=0x0103; V_OUT1=0x0105; A_OUT1=0x0107
    OUT1  =0x0109; CCCV1 =0x010A
    V_SET2=0x010B; A_SET2=0x010D; V_OUT2=0x010F; A_OUT2=0x0111
    OUT2  =0x0113; CCCV2 =0x0114
    V_SETx=0x0115; A_SETx=0x0117; V_OUTx=0x0119; A_OUTx=0x011B
    OUTx  =0x011D; CCCVx =0x011F

def crc16(d):
    c=0xFFFF
    for b in d:
        c^=b
        for _ in range(8): c=(c>>1)^0xA001 if c&1 else c>>1
    return c

def w6(sl,a,v):
    f=struct.pack('>BBHH',sl,0x06,a,v); return f+struct.pack('<H',crc16(f))
def rd(sl,a,n):
    f=struct.pack('>BBHH',sl,0x03,a,n); return f+struct.pack('<H',crc16(f))
def wrm(sl,a,vs):
    n=len(vs); d=b''.join(struct.pack('>H',v&0xFFFF) for v in vs)
    f=struct.pack('>BBHHB',sl,0x10,a,n,n*2)+d; return f+struct.pack('<H',crc16(f))
def parse_rd(d,n):
    if len(d)<5 or d[1]!=0x03 or d[2]!=n*2 or len(d)<3+n*2+2: return None
    vs=[struct.unpack_from('>H',d,3+i*2)[0] for i in range(n)]
    return vs if crc16(d[:3+n*2])==struct.unpack_from('<H',d,3+n*2)[0] else None


@dataclass
class ChanState:
    set_v:float=5.0;  set_a:float=1.0
    act_v:float=0.0;  act_a:float=0.0
    cc_cv:int=0;      output:bool=False
    hist_v:list=field(default_factory=list)
    hist_a:list=field(default_factory=list)


class PSUProtocol:
    def __init__(self):
        self.port      = None
        self._ser_lock = threading.RLock()   # FIX5: protect serial port
        self.ch        = [ChanState(), ChanState()]
        self.sp_st     = ChanState()
        self.slave     = 1
        self.mode      = MODE_INDEP
        self.connected = False
        self._running  = False
        self._poll_t   = None
        self._cmd_q: queue.Queue = queue.Queue(maxsize=8)
        self._stop_evt = threading.Event()   # FIX2: clean shutdown signal
        self.on_conn:   Optional[Callable] = None  # only conn changes need signal
        self.on_log:    Optional[Callable] = None
        self._err = 0
        self._rx_count = 0  # increments on every valid RX from PSU

    def _log(self, lv, msg):
        getattr(logger, lv)(msg)
        if self.on_log: self.on_log(lv, msg)

    def list_ports(self):
        if not SERIAL_AVAILABLE: return []
        return [(p.device,p.description) for p in serial.tools.list_ports.comports()]

    # ─── Connection ────────────────────────────────────────────────
    def connect(self, port, baud=9600, slave=1):
        try:
            if self.port and self.port.is_open: self._close_port()
            import sys
            pname = port
            if sys.platform=='win32':
                n=''.join(filter(str.isdigit, port))
                if n and int(n)>=10: pname=f'\\\\.\\{port}'
            self._log("info", f"Connecting → {port} @ {baud}, slave {slave}")
            self.port = serial.Serial(pname, baud, bytesize=8, parity='N',
                                      stopbits=1, timeout=SERIAL_TIMEOUT)
            self.slave = slave
            # Lock panel
            self._sr(w6(slave,R.REMOTE,1), 8)
            self._sr(w6(slave,R.REMOTE,1), 8)
            time.sleep(0.08)
            # SAFETY STEP 1: Turn OFF both outputs immediately
            # PSU may have outputs ON from previous session
            self._sr(w6(slave, R.OUT1, 1), 8)   # 1 = OFF
            self._sr(w6(slave, R.OUT2, 1), 8)   # 1 = OFF
            time.sleep(0.03)
            # SAFETY STEP 2: Write safe setpoints BEFORE initial_read
            # PSU internal EEPROM may have 30V stored — overwrite immediately
            self._safe_set_initial(slave)
            time.sleep(0.03)
            # Now read the actual PSU state
            self._initial_read()
            self.connected=True; self._err=0
            self._stop_evt.clear()
            self._running=True
            self._poll_t=threading.Thread(target=self._run, daemon=True, name="PSUPoll")
            self._poll_t.start()
            # FIX1: enqueue INDEP mode — self.mode updated IMMEDIATELY here
            # so poll thread starts reading correct registers right away
            self.mode = MODE_INDEP
            self._enqueue(('mode', MODE_INDEP))
            if self.on_conn: self.on_conn(True)
            self._log("info", "Connected OK → switching to INDEP mode")
            return True,""
        except Exception as e:
            msg=str(e); self._log("error", f"Connect FAIL: {msg}")
            if "22" in msg or "Incorrect function" in msg:
                msg=("COM port locked (OSError 22).\n"
                     "Device Manager → USB-Serial → Properties\n"
                     "→ Port Settings → Baud: 9600→4800→OK, then 4800→9600→OK")
            return False,msg

    def _safe_set_initial(self, slave):
        """Write safe setpoints immediately after REMOTE=1.
        Prevents PSU internal EEPROM value (may be 30V) from appearing on
        output terminals before we set our own values."""
        try:
            # Set both channels to current UI setpoint values
            for ch in range(2):
                vm = int(self.ch[ch].set_v * 1000)
                am = int(self.ch[ch].set_a * 1000)
                vm = max(0, min(vm, 30000))
                am = max(0, min(am, 10000))
                base = [R.V_SET1, R.V_SET2][ch]
                self._sr(wrm(slave, base, [0, vm, 0, am]), 8)
                self._log("debug", f"Safe init CH{ch+1}: {vm/1000:.3f}V {am/1000:.3f}A")
        except Exception as e:
            self._log("warning", f"Safe init setpoint: {e}")

    def _initial_read(self):
        """Read PSU state at connect time."""
        try:
            # Read actual mode from PSU
            r = self._sr(rd(self.slave, R.MODE, 1), 7)
            if r:
                v = parse_rd(r, 1)
                if v:
                    self.mode = v[0]
                    self._log("info", f"PSU mode at connect: {MODE_NAMES.get(self.mode,'?')} ({self.mode})")
            # Read CH outputs
            for ch in range(2):
                r2 = self._sr(rd(self.slave,[R.OUT1,R.OUT2][ch],1), 7)
                if r2:
                    v2 = parse_rd(r2,1)
                    if v2:
                        raw=v2[0]; self.ch[ch].output=(raw==1)
                        self._log("debug",f"Init CH{ch+1} output raw=0x{raw:04X} → {'ON' if raw==1 else 'OFF'}")
            # Read CH actuals
            for ch in range(2):
                r3 = self._sr(rd(self.slave,[R.V_OUT1,R.V_OUT2][ch],4), 13)
                if r3:
                    v3=parse_rd(r3,4)
                    if v3 and len(v3)>=4:
                        self.ch[ch].act_v=v3[1]/1000.0; self.ch[ch].act_a=v3[3]/1000.0
                self._log("debug",
                    f"Initial CH{ch+1}: {self.ch[ch].act_v:.3f}V "
                    f"{self.ch[ch].act_a:.3f}A output={'ON' if self.ch[ch].output else 'OFF'}")
        except Exception as e:
            self._log("warning", f"Initial read: {e}")

    def disconnect(self):
        """Fully non-blocking disconnect — UI thread never blocks.
        Port close happens on a daemon thread to avoid CloseHandle() freeze.
        """
        self._log("info","Disconnecting...")
        self._running = False
        self._stop_evt.set()
        self.connected = False
        # Notify UI immediately — don't wait for serial to close
        if self.on_conn: self.on_conn(False)
        # Close port on background thread — avoids Windows CloseHandle() freeze
        # when USB-Serial driver has a pending ReadFile()
        port_to_close = self.port
        slave = self.slave
        self.port = None   # detach immediately so poll thread stops using it
        def _bg_close():
            try:
                if port_to_close and port_to_close.is_open:
                    # Turn off outputs before releasing remote control
                    try:
                        port_to_close.write(w6(slave, R.OUT1, 1)); time.sleep(0.02)
                        port_to_close.write(w6(slave, R.OUT2, 1)); time.sleep(0.02)
                    except: pass
                    # Release remote control (gives panel back to user)
                    try:
                        port_to_close.write(w6(slave, R.REMOTE, 0))
                        time.sleep(0.05)
                    except: pass
                    try: port_to_close.close()
                    except: pass
            except: pass
            self._log("info","Disconnected (bg)")
        t = threading.Thread(target=_bg_close, daemon=True, name="PortClose")
        t.start()

    def _close_port(self):
        """Close port — called only from reset_port(). Turns off outputs first."""
        if self.port:
            p, self.port = self.port, None
            try:
                if p.is_open:
                    # Turn off both outputs before releasing remote control
                    try:
                        p.write(w6(self.slave, R.OUT1, 1)); time.sleep(0.02)
                        p.write(w6(self.slave, R.OUT2, 1)); time.sleep(0.02)
                    except: pass
                    try: p.write(w6(self.slave, R.REMOTE, 0)); time.sleep(0.03)
                    except: pass
                    try: p.close()
                    except: pass
            except: pass

    def reset_port(self, port, baud=9600, slave=1):
        self._log("warning","Force-resetting port...")
        self._running=False; self._stop_evt.set()
        if self._poll_t and self._poll_t.is_alive():
            self._poll_t.join(timeout=1.0)
        with self._ser_lock:
            if self.port:
                try: self.port.close()
                except: pass
                self.port=None
        time.sleep(0.35)
        return self.connect(port,baud,slave)

    def _sr(self, req, exp):
        """Serial send+receive. Handles port=None race from disconnect()."""
        port = self.port   # snapshot — disconnect() may set self.port=None
        if port is None: return None
        with self._ser_lock:
            if not port.is_open: return None
            try:
                port.reset_input_buffer()
                port.write(req)
                r = port.read(exp)
                result = r if len(r)>=exp-2 else None
                if result: self._rx_count += 1  # valid RX from PSU
                # Track consecutive null reads for watchdog
                if result is None:
                    self._null_reads = getattr(self,'_null_reads',0) + 1
                    if self._null_reads >= 30:  # 30 × 0.15s = 4.5s no response
                        self._log("warning",
                            f"Port non-responsive ({self._null_reads} null reads) "
                            f"— USB-Serial driver may be frozen")
                        self._null_reads = 0  # reset after warning
                else:
                    self._null_reads = 0
                return result
            except Exception as e:
                logger.debug(f"Serial: {e}"); return None

    # ─── Command queue (non-blocking for UI thread) ────────────────
    def _enqueue(self, cmd):
        try: self._cmd_q.put_nowait(cmd)
        except queue.Full:
            try: self._cmd_q.get_nowait()
            except: pass
            try: self._cmd_q.put_nowait(cmd)
            except: pass

    def set_mode(self, mode):
        # FIX1: update self.mode IMMEDIATELY so poll reads correct registers
        self.mode = mode
        self._enqueue(('mode', mode))

    def set_va(self, ch, v, a):
        vm=max(0,min(int(v*1000),30000)); am=max(0,min(int(a*1000),10000))
        self.ch[ch].set_v=v; self.ch[ch].set_a=a
        self._enqueue(('va',ch,vm,am))

    def set_va_ser(self, v, a):
        vm=max(0,min(int(v*1000),61000)); am=max(0,min(int(a*1000),10500))
        self.sp_st.set_v=v; self.sp_st.set_a=a
        self._enqueue(('va_sp',vm,am))

    def set_va_par(self, v, a):
        vm=max(0,min(int(v*1000),30000)); am=max(0,min(int(a*1000),10000))
        self.sp_st.set_v=v; self.sp_st.set_a=a
        self._enqueue(('va_sp',vm,am))

    def set_va_serpar(self, v, a, mode):
        if mode==MODE_SER: self.set_va_ser(v,a)
        else: self.set_va_par(v,a)

    def set_output(self, ch, on):
        self._enqueue(('out',ch,on))

    def set_output_serpar(self, mode, on):
        self._enqueue(('out_sp',on))

    # ─── Command execution (poll thread) ───────────────────────────
    def _exec_cmd(self, cmd):
        try:
            op=cmd[0]
            if op=='va':
                _,ch,vm,am=cmd
                r=self._sr(wrm(self.slave,[R.V_SET1,R.V_SET2][ch],[0,vm,0,am]),8)
                self._log("debug",f"CH{ch+1} setpt {vm/1000:.3f}V {am/1000:.3f}A → {'OK' if r else 'FAIL'}")
            elif op=='va_sp':
                _,vm,am=cmd
                r=self._sr(wrm(self.slave,R.V_SETx,[0,vm,0,am]),8)
                self._log("debug",f"SP setpt {vm/1000:.3f}V {am/1000:.3f}A → {'OK' if r else 'FAIL'}")
            elif op=='out':
                _,ch,on=cmd; addr=[R.OUT1,R.OUT2][ch]; val=0 if on else 1
                self._sr(w6(self.slave,addr,val),8); time.sleep(0.01)
                r=self._sr(w6(self.slave,addr,val),8)
                if r: self.ch[ch].output=on
                self._log("info",f"CH{ch+1} output {'ON' if on else 'OFF'} → {'OK' if r else 'FAIL'}")
            elif op=='out_sp':
                _,on=cmd; val=0 if on else 1
                self._sr(w6(self.slave,R.OUTx,val),8); time.sleep(0.01)
                r=self._sr(w6(self.slave,R.OUTx,val),8)
                if r: self.sp_st.output=on
                self._log("info",f"SP output {'ON' if on else 'OFF'} → {'OK' if r else 'FAIL'}")
            elif op=='mode':
                _,mode=cmd
                self._log("info",f"Mode CMD → {MODE_NAMES[mode]}")
                self._sr(w6(self.slave,R.MODE,mode),8)
                self._sr(w6(self.slave,R.MODE,mode),8)
                time.sleep(0.05)
                if mode==MODE_INDEP:
                    # Step 1: Write correct setpoints BEFORE magic sequence
                    # Magic writes (1 << 16)|0x86A0 = 100V to V_SET which causes
                    # a 30V spike (PSU clamps to max). Writing safe values first
                    # minimizes the window where wrong voltage appears.
                    for i,base in enumerate([R.V_SET1,R.V_SET2]):
                        vm=int(self.ch[i].set_v*1000); am=int(self.ch[i].set_a*1000)
                        self._sr(wrm(self.slave,base,[0,vm,0,am]),8); time.sleep(0.02)
                    # Step 2: Magic relay switch sequence
                    for a in [0x0101,0x010B,0x0103,0x010D]:
                        self._sr(wrm(self.slave,a,[1,MODE_MAGIC]),8); time.sleep(0.02)
                    # Step 3: Restore correct setpoints (magic overwrote them)
                    for i,base in enumerate([R.V_SET1,R.V_SET2]):
                        vm=int(self.ch[i].set_v*1000); am=int(self.ch[i].set_a*1000)
                        self._sr(wrm(self.slave,base,[0,vm,0,am]),8); time.sleep(0.02)
                else:
                    vm=int(self.sp_st.set_v*1000); am=int(self.sp_st.set_a*1000)
                    # Same pattern: safe setpoint → magic → restore
                    self._sr(wrm(self.slave,R.V_SETx,[0,vm,0,am]),8); time.sleep(0.02)
                    self._sr(wrm(self.slave,R.V_SETx,[1,MODE_MAGIC]),8); time.sleep(0.02)
                    self._sr(wrm(self.slave,R.A_SETx,[1,MODE_MAGIC]),8); time.sleep(0.02)
                    self._sr(wrm(self.slave,R.V_SETx,[0,vm,0,am]),8)
                # After mode switch: force outputs OFF in PSU registers
                # PSU hardware turns output off, but register may retain old state
                # Writing OFF explicitly ensures poll reads correct state after grace period
                if mode == MODE_INDEP:
                    self._sr(w6(self.slave, R.OUT1, 1), 8)  # 1=OFF
                    self._sr(w6(self.slave, R.OUT2, 1), 8)
                    self.ch[0].output = False
                    self.ch[1].output = False
                else:
                    self._sr(w6(self.slave, R.OUTx, 1), 8)  # 1=OFF
                    self.sp_st.output = False
                self.mode = mode
                self._log("info",f"Mode set: {MODE_NAMES[mode]}")
        except Exception as e:
            self._log("error",f"cmd {cmd[0]}: {e}")

    # ─── Main poll loop ────────────────────────────────────────────
    def _run(self):
        self._log("info","Poll thread started")
        null_reads = 0   # consecutive None reads (port frozen watchdog)
        MAX_NULL = 20    # 20 × 0.15s = 3s of no data → port frozen

        while self._running and not self._stop_evt.is_set():
            # 1. Drain command queue first
            drained = 0
            while drained < 4:
                try:
                    cmd=self._cmd_q.get_nowait(); self._exec_cmd(cmd); drained+=1
                except queue.Empty: break

            # Check port still valid (disconnect() sets self.port=None)
            if self.port is None:
                break

            # 2. Poll actuals
            try:
                prev_v1 = self.ch[0].act_v if self.mode==MODE_INDEP else self.sp_st.act_v

                if self.mode==MODE_INDEP:
                    self._read_ch(0); self._read_ch(1)
                else:
                    self._read_serpar()

                self._err=0
                # Watchdog: check if data is actually changing
                # (if port frozen, reads return cached values = same every cycle)
                # We count None returns from _sr() instead
                null_reads = 0  # reset on successful parse

            except Exception as e:
                self._err+=1
                self._log("error",f"Poll [{self._err}]: {e}")
                if self._err>=8:
                    self._log("critical","8 errors → auto-disconnect")
                    self.connected=False
                    if self.on_conn: self.on_conn(False)
                    break

            sleep_t = 0.15 if self._err==0 else 0.05
            self._stop_evt.wait(timeout=sleep_t)

        self._log("info","Poll thread stopped")

    # ─── Read functions ────────────────────────────────────────────
    def _read_ch(self, ch):
        base=[R.V_OUT1,R.V_OUT2][ch]; obase=[R.OUT1,R.OUT2][ch]
        r=self._sr(rd(self.slave,base,4),13)
        if r:
            v=parse_rd(r,4)
            if v and len(v)>=4:
                self.ch[ch].act_v=v[1]/1000.0; self.ch[ch].act_a=v[3]/1000.0
                logger.debug(f"CH{ch+1} actuals: {self.ch[ch].act_v:.3f}V {self.ch[ch].act_a:.3f}A")
        r2=self._sr(rd(self.slave,obase,1),7)
        if r2:
            v2=parse_rd(r2,1)
            if v2: raw=v2[0]; self.ch[ch].output=(raw==1)
        H=120
        self.ch[ch].hist_v.append(self.ch[ch].act_v)
        self.ch[ch].hist_a.append(self.ch[ch].act_a)
        if len(self.ch[ch].hist_v)>H: del self.ch[ch].hist_v[0]
        if len(self.ch[ch].hist_a)>H: del self.ch[ch].hist_a[0]

    def _read_serpar(self):
        r=self._sr(rd(self.slave,R.V_OUTx,4),13)
        if r:
            v=parse_rd(r,4)
            if v and len(v)>=4:
                self.sp_st.act_v=v[1]/1000.0; self.sp_st.act_a=v[3]/1000.0
                logger.debug(f"{MODE_NAMES[self.mode]} actuals: {self.sp_st.act_v:.3f}V {self.sp_st.act_a:.3f}A")
        # NOTE: OUTx (0x011D) always reads 1 in SER/PAR mode regardless of actual
        # output state (confirmed from USB captures). Output state derived from
        # voltage in UI (_refresh). Skip reading OUTx to save one serial round-trip.
        H=120
        self.sp_st.hist_v.append(self.sp_st.act_v)
        self.sp_st.hist_a.append(self.sp_st.act_a)
        if len(self.sp_st.hist_v)>H: del self.sp_st.hist_v[0]
        if len(self.sp_st.hist_a)>H: del self.sp_st.hist_a[0]
