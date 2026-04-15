"""
KUAIQU Dual Channel PSU Controller v4.3
TrAx Electronic Brain 2026
"""
import sys, math, time, signal, os, traceback, gc
gc.set_threshold(2000, 20, 20)
from collections import deque
from PyQt6.QtWidgets import *
from PyQt6.QtCore import *
from PyQt6.QtGui import *

try:
    from protocol import PSUProtocol, MODE_INDEP, MODE_SER, MODE_PAR, MODE_NAMES, LOG_PATH
    PROTO_OK = True
except ImportError:
    PROTO_OK=False; MODE_INDEP=0; MODE_SER=2; MODE_PAR=1
    MODE_NAMES={0:"INDEP",2:"SER",1:"PAR"}; LOG_PATH="psu_log.txt"

# ── Palette ───────────────────────────────────────────────────────────────────
_DARK = dict(
    BG="#0D1117", PANEL="#161B22", BORDER="#30363D",
    TXT="#E6EDF3", DIM="#8B949E",
)
_LIGHT = dict(
    BG="#F0F2F5", PANEL="#FFFFFF", BORDER="#C8CDD4",
    TXT="#1A1F2E", DIM="#5A6472",
)
VOLT="#00AACC"; AMP="#E05A20"; WATT="#5EB000"
GREEN="#2EA043"; RED="#D1392B"; PURPLE="#7C4DCA"; ORANGE="#CC7A00"
CH_CLR=[VOLT, PURPLE]
CC_C=AMP; CV_C=VOLT
CH_BORDER_ALPHA="99"

_theme = "dark"
def _apply_theme(t):
    global _theme, BG, PANEL, BORDER, TXT, DIM, VOLT, AMP, WATT, GREEN, RED, PURPLE, ORANGE
    _theme = t
    p = _DARK if t=="dark" else _LIGHT
    BG=p["BG"]; PANEL=p["PANEL"]; BORDER=p["BORDER"]
    TXT=p["TXT"]; DIM=p["DIM"]
    if t=="dark":
        VOLT="#00D4FF"; AMP="#FF6B35"; WATT="#A8FF3E"
        GREEN="#3FB950"; RED="#F85149"; PURPLE="#C792EA"; ORANGE="#FFA657"
    else:
        VOLT="#007799"; AMP="#B03000"; WATT="#2D7000"
        GREEN="#166028"; RED="#A01818"; PURPLE="#4A28A0"; ORANGE="#8A4200"
_apply_theme("dark")

def _build_style():
    pressed_bg = "#21262D" if _theme=="dark" else "#D0D4DC"
    log_bg = "#050A0E" if _theme=="dark" else "#F8FAFC"
    return f"""
QWidget{{background:{BG};color:{TXT};font-family:'Consolas','Courier New',monospace;}}
QGroupBox{{border:1px solid {BORDER};border-radius:6px;margin-top:18px;
           color:{DIM};font-size:10px;font-weight:bold;letter-spacing:2px;}}
QGroupBox::title{{subcontrol-origin:margin;left:10px;padding:0 4px;}}
QComboBox,QDoubleSpinBox{{background:{PANEL};border:1px solid {BORDER};
   color:{TXT};border-radius:4px;padding:3px 8px;font-size:12px;min-height:22px;}}
QPushButton{{background:{PANEL};border:1px solid {BORDER};color:{TXT};
             border-radius:4px;padding:5px 10px;font-size:12px;}}
QPushButton:hover{{border-color:{VOLT};color:{VOLT};}}
QPushButton:pressed{{background:{pressed_bg};}}
QSlider::groove:horizontal{{height:4px;background:{BORDER};border-radius:2px;}}
QSlider::handle:horizontal{{width:14px;height:14px;margin:-5px 0;
                              background:{VOLT};border-radius:7px;}}
QSlider::sub-page:horizontal{{background:{VOLT};border-radius:2px;}}
QTextEdit{{background:{log_bg};color:{WATT};border:1px solid {BORDER};
           font-family:'Consolas','Courier New',monospace;font-size:10px;}}
"""
STYLE = _build_style()

def btn_s(c,inv=False,minw=None):
    ws=f"min-width:{minw}px;" if minw else ""
    # text on inverted background: white on dark theme, white on light (colored bg)
    inv_txt = "#FFFFFF"
    hover_txt = BG if _theme=="dark" else "#FFFFFF"
    if inv: return (f"QPushButton{{{ws}background:{c};border:1px solid {c};color:{inv_txt};"
                    f"border-radius:4px;padding:5px 10px;font-weight:bold;}}"
                    f"QPushButton:hover{{opacity:0.85;}}")
    return (f"QPushButton{{{ws}background:{PANEL};border:1px solid {c};color:{c};"
            f"border-radius:4px;padding:5px 10px;font-weight:bold;}}"
            f"QPushButton:hover{{background:{c};color:{hover_txt};}}")

def ch_frame_style(color, obj_name):
    """Outer channel frame — uses objectName selector so it DOESN'T cascade to children."""
    return (
        f"QGroupBox#{obj_name} {{ border:2px solid {color}; border-radius:8px; "
        f"margin-top:20px; color:{color}; font-size:10px; font-weight:bold; letter-spacing:2px; }}"
        f"QGroupBox#{obj_name}::title {{ subcontrol-origin:margin; left:10px; padding:0 5px; background:{BG}; }}"
    )

def inner_grp_style(color):
    """Inner QGroupBox — zero borders, only colored title text. Fully identical both channels."""
    return (
        f"QGroupBox {{ border:none; border-radius:0; "
        f"margin-top:14px; padding-top:4px; color:{color}; font-size:10px; font-weight:bold; }}"
        f"QGroupBox::title {{ subcontrol-origin:margin; left:8px; padding:0 4px; }}"
    )


# ── Graph (cached pixmap — pre-allocated Qt objects, bulletproof painter) ─────
class Graph(QWidget):
    def __init__(self,c=VOLT,n=120,parent=None):
        super().__init__(parent)
        self._c=c; self._d=deque(maxlen=n); self._dirty=True
        self._cache=None; self._last_draw=0.0; self.setMinimumHeight(55)
        # Pre-allocate — avoids per-frame Qt object creation & GC pressure
        self._pen=QPen(QColor(c),1.5)
        self._brush_c=QColor(c); self._brush_c.setAlpha(28)
        self._lbl_c=QColor(c); self._font=QFont("Consolas",8)
        self._panel_c=QColor(PANEL)

    def push(self,v):
        self._d.append(float(v)); self._dirty=True
        if time.time()-self._last_draw>=0.1: self.update()  # throttle 10fps

    def paintEvent(self,_):
        try:
            sz=self.size()
            if sz.width()<=0 or sz.height()<=0: return
            if self._dirty or self._cache is None or self._cache.size()!=sz:
                if self._cache is None or self._cache.size()!=sz:
                    self._cache=QPixmap(sz)
                    if self._cache.isNull(): return
                self._render(self._cache); self._dirty=False; self._last_draw=time.time()
            if self._cache is None or self._cache.isNull(): return
            p=QPainter(self)
            if p.isActive(): p.drawPixmap(0,0,self._cache); p.end()
        except Exception: pass

    def _render(self,pm):
        pm.fill(QColor(PANEL)); p=QPainter(pm)  # citim PANEL curent (se schimba cu tema)
        if not p.isActive(): return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r=pm.rect(); data=list(self._d)
        if len(data)<2 or r.width()<=0 or r.height()<=0: p.end(); return
        try:
            mx=max(data)*1.1 if max(data)>0.001 else 1.0
            n=len(data); dx=r.width()/max(n-1,1)
            def y(v): return max(0,min(int(r.height()-(v/mx)*r.height()*0.88),r.height()))
            path=QPainterPath(); path.moveTo(0,r.height()); path.lineTo(0,y(data[0]))
            for i in range(1,n): path.lineTo(i*dx,y(data[i]))
            path.lineTo((n-1)*dx,r.height()); path.closeSubpath()
            p.fillPath(path,self._brush_c)
            p.setPen(self._pen)
            for i in range(1,n): p.drawLine(int((i-1)*dx),y(data[i-1]),int(i*dx),y(data[i]))
            p.setPen(self._lbl_c); p.setFont(self._font)
            p.drawText(3,11,f"{data[-1]:.3f}")
        finally: p.end()


# ── BigNum display (compact height) ──────────────────────────────────────────
class BigNum(QWidget):
    def __init__(self,unit="V",color=VOLT,parent=None):
        super().__init__(parent); self._v="0.000"; self._u=unit; self._c=color
        self.setMinimumSize(140,50); self.setMaximumHeight(58)

    def set(self,v):
        self._v=f"{v:6.2f}" if abs(v)>=10 else f"{v:6.3f}"; self.update()

    def paintEvent(self,_):
        p=QPainter(self)
        if not p.isActive(): return
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            r=self.rect(); p.fillRect(r,QColor(PANEL))  # PANEL curent (tema)
            p.setPen(QPen(QColor(self._c),1)); p.drawRoundedRect(r.adjusted(1,1,-1,-1),4,4)
            g=QColor(self._c); g.setAlpha(16)
            f=QFont("Consolas",22,QFont.Weight.Bold); p.setFont(f)
            p.setPen(QPen(g,8)); p.drawText(r.adjusted(0,0,-32,0),Qt.AlignmentFlag.AlignCenter,self._v.strip())
            p.setPen(QColor(self._c)); p.drawText(r.adjusted(0,0,-32,0),Qt.AlignmentFlag.AlignCenter,self._v.strip())
            p.setFont(QFont("Consolas",10,QFont.Weight.Bold))
            p.drawText(QRect(r.right()-32,r.top(),30,r.height()),Qt.AlignmentFlag.AlignCenter,self._u)
        finally:
            p.end()


# ── Channel panel (INDEP) ─────────────────────────────────────────────────────
class ChPanel(QWidget):
    s_va =pyqtSignal(int,float,float)
    s_out=pyqtSignal(int,bool)

    def __init__(self,ch,parent=None):
        super().__init__(parent); self.ch=ch; self.cc=CH_CLR[ch]
        self._blk=False; self.pre=[(5.0,1.0),(12.0,2.0),(3.3,0.5),(24.0,0.1)]; self._build()

    def _build(self):
        L=QVBoxLayout(self); L.setSpacing(4)
        # Header row
        hdr=QHBoxLayout()
        lb=QLabel(f"CH {self.ch+1}"); lb.setFont(QFont("Consolas",11,QFont.Weight.Bold))
        lb.setStyleSheet(f"color:{self.cc};letter-spacing:3px;"); hdr.addWidget(lb); hdr.addStretch()
        self.badge=QLabel("CV"); self.badge.setFixedSize(28,15)
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.setStyleSheet(f"background:{CV_C};color:#000;border-radius:3px;font-size:9px;font-weight:bold;")
        hdr.addWidget(self.badge)
        self.out_btn=QPushButton("○ OUTPUT OFF"); self.out_btn.setCheckable(True)
        self.out_btn.setMinimumWidth(112)
        self.out_btn.clicked.connect(lambda c:(self.s_out.emit(self.ch,c),self._upd_out(c)))
        self._upd_out(False); hdr.addWidget(self.out_btn); L.addLayout(hdr)
        # Displays — compact height
        dl=QHBoxLayout(); dl.setSpacing(4)
        self.dv=BigNum("V",self.cc); self.da=BigNum("A",AMP); self.dw=BigNum("W",WATT)
        dl.addWidget(self.dv,3); dl.addWidget(self.da,3); dl.addWidget(self.dw,2); L.addLayout(dl)
        # Setpoints
        sg=QGroupBox("SETPOINT"); sg.setStyleSheet(inner_grp_style(self.cc)); sl=QGridLayout(sg); sl.setSpacing(3)
        sl.addWidget(QLabel("V"),0,0)
        self.v_sp=QDoubleSpinBox(); self.v_sp.setRange(0,30); self.v_sp.setDecimals(3)
        self.v_sp.setSingleStep(0.1); self.v_sp.setValue(5.0); self.v_sp.setSuffix(" V")
        sl.addWidget(self.v_sp,0,1)
        self.v_sl=QSlider(Qt.Orientation.Horizontal); self.v_sl.setRange(0,30000); self.v_sl.setValue(5000)
        sl.addWidget(self.v_sl,0,2)
        sl.addWidget(QLabel("A"),1,0)
        self.a_sp=QDoubleSpinBox(); self.a_sp.setRange(0,10); self.a_sp.setDecimals(3)
        self.a_sp.setSingleStep(0.1); self.a_sp.setValue(1.0); self.a_sp.setSuffix(" A")
        sl.addWidget(self.a_sp,1,1)
        self.a_sl=QSlider(Qt.Orientation.Horizontal); self.a_sl.setRange(0,10000); self.a_sl.setValue(1000)
        sl.addWidget(self.a_sl,1,2)
        self.apply_btn=QPushButton("⚡ APPLY"); self.apply_btn.setStyleSheet(btn_s(self.cc))
        self.apply_btn.clicked.connect(self._apply)
        sl.addWidget(self.apply_btn,0,3,2,1); L.addWidget(sg)
        # Graphs
        gl=QHBoxLayout(); gl.setSpacing(4)
        self.gv=Graph(self.cc); self.ga=Graph(AMP)
        for g,t in[(self.gv,"V(t)"),(self.ga,"A(t)")]:
            gb=QGroupBox(t); gb.setStyleSheet(inner_grp_style(self.cc)); gbl=QVBoxLayout(gb); gbl.setContentsMargins(4,16,4,4); gbl.addWidget(g); gl.addWidget(gb)
        L.addLayout(gl)
        # Presets
        mg=QGroupBox("MEMORY"); mg.setStyleSheet(inner_grp_style(self.cc))
        ml_wrap=QVBoxLayout(mg); ml_wrap.setContentsMargins(4,18,4,6)
        ml=QHBoxLayout(); ml.setSpacing(6); ml.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ml_wrap.addLayout(ml); self.mbtn=[]
        for i in range(4):
            v_val, a_val = self.pre[i]
            b=QPushButton()
            b.setFixedSize(72,42)
            _lbl=QLabel(f"M{i+1}",b); _lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            _lbl.setStyleSheet(f"font-size:14px;font-weight:bold;font-family:Consolas;color:{self.cc};background:transparent;border:none;")
            _sub=QLabel(f"{v_val:.1f}V/{a_val:.1f}A",b); _sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
            _sub.setStyleSheet(f"font-size:8px;font-family:Consolas;color:{self.cc};background:transparent;border:none;")
            _vl=QVBoxLayout(b); _vl.setContentsMargins(0,3,0,2); _vl.setSpacing(0)
            _vl.addWidget(_lbl); _vl.addWidget(_sub)
            b.setStyleSheet(f"QPushButton{{background:{PANEL};border:1px solid {BORDER};border-radius:4px;padding:0;}}QPushButton:hover{{border:1px solid {self.cc};}}")
            b.setToolTip(f"M{i+1}: {v_val}V / {a_val}A  (Right-click to save)")
            b.clicked.connect(lambda _,x=i:self._load(x))
            b.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            b.customContextMenuRequested.connect(lambda pos,x=i,btn=b:self._pmenu(pos,x,btn))
            ml.addWidget(b); self.mbtn.append(b)
        mg.setMaximumHeight(82); L.addWidget(mg)
        self.v_sp.valueChanged.connect(self._vs); self.v_sl.valueChanged.connect(self._vsl)
        self.a_sp.valueChanged.connect(self._as_); self.a_sl.valueChanged.connect(self._asl)

    def _vs(self,v):
        if self._blk: return
        self._blk=True; self.v_sl.setValue(int(v*1000)); self._blk=False
    def _vsl(self,v):
        if self._blk: return
        self._blk=True; self.v_sp.setValue(v/1000); self._blk=False
    def _as_(self,a):
        if self._blk: return
        self._blk=True; self.a_sl.setValue(int(a*1000)); self._blk=False
    def _asl(self,a):
        if self._blk: return
        self._blk=True; self.a_sp.setValue(a/1000); self._blk=False
    def _apply(self): self.s_va.emit(self.ch,self.v_sp.value(),self.a_sp.value())
    def _upd_out(self,on):
        if on: self.out_btn.setText("● OUTPUT ON"); self.out_btn.setStyleSheet(btn_s(GREEN,True,112))
        else:  self.out_btn.setText("○ OUTPUT OFF"); self.out_btn.setStyleSheet(btn_s(RED,False,112))

    def refresh_theme(self):
        """Rebuild all button styles for current theme."""
        self.apply_btn.setStyleSheet(btn_s(self.cc))
        self._upd_out(self.out_btn.isChecked())
        for b in self.mbtn:
            b.setStyleSheet(f"QPushButton{{background:{PANEL};border:1px solid {BORDER};"
                           f"border-radius:4px;padding:0;}}QPushButton:hover{{border:1px solid {self.cc};}}")
    def _load(self,i):
        self.v_sp.setValue(self.pre[i][0]); self.a_sp.setValue(self.pre[i][1]); self._apply()
    def _pmenu(self,pos,i,btn):
        m=QMenu(self); sa=m.addAction(f"Save→M{i+1}"); la=m.addAction(f"Load M{i+1}")
        if m.exec(btn.mapToGlobal(pos))==sa:
            self.pre[i]=(self.v_sp.value(),self.a_sp.value())
            v_val,a_val=self.pre[i]
            btn.setText(f"M{i+1}\n{v_val:.1f}V/{a_val:.1f}A")
            btn.setToolTip(f"M{i+1}: {v_val}V / {a_val}A")
    def update_data(self,v,a,cc_cv,output):
        self.dv.set(v); self.da.set(a); self.dw.set(v*a)
        self.gv.push(v); self.ga.push(a)
        self.badge.setText("CC" if cc_cv else "CV")
        self.badge.setStyleSheet(f"background:{CC_C if cc_cv else CV_C};color:#000;"
                                  f"border-radius:3px;font-size:9px;font-weight:bold;")
        # Sync button state (no signal)
        if self.out_btn.isChecked()!=output:
            self.out_btn.blockSignals(True); self.out_btn.setChecked(output)
            self._upd_out(output); self.out_btn.blockSignals(False)


# ── SER/PAR panel ─────────────────────────────────────────────────────────────
class SerParPanel(QWidget):
    s_va =pyqtSignal(int,float,float)
    s_out=pyqtSignal(int,bool)

    def __init__(self,mode,parent=None):
        super().__init__(parent); self.mode=mode
        self.cc=ORANGE if mode==MODE_SER else GREEN
        self.v_max=61.0 if mode==MODE_SER else 30.0
        self.a_max=10.5 if mode==MODE_SER else 20.0
        self._blk=False; self._build()

    def _build(self):
        L=QVBoxLayout(self); L.setSpacing(5)
        desc=("SERIES  —  max 60V / 10.5A" if self.mode==MODE_SER
              else "PARALLEL  —  max 30V / 20A total")
        lb=QLabel(desc); lb.setFont(QFont("Consolas",10,QFont.Weight.Bold))
        lb.setStyleSheet(f"color:{self.cc};"); L.addWidget(lb)
        dl=QHBoxLayout(); dl.setSpacing(4)
        self.dv=BigNum("V",self.cc); self.da=BigNum("A",AMP); self.dw=BigNum("W",WATT)
        dl.addWidget(self.dv,3); dl.addWidget(self.da,3); dl.addWidget(self.dw,2); L.addLayout(dl)
        sg=QGroupBox("SETPOINT"); sl=QGridLayout(sg); sl.setSpacing(3)
        sl.addWidget(QLabel("V"),0,0)
        self.v_sp=QDoubleSpinBox(); self.v_sp.setRange(0,self.v_max); self.v_sp.setDecimals(3)
        self.v_sp.setSingleStep(0.5); self.v_sp.setValue(10.0); self.v_sp.setSuffix(" V")
        sl.addWidget(self.v_sp,0,1)
        self.v_sl=QSlider(Qt.Orientation.Horizontal); self.v_sl.setRange(0,int(self.v_max*1000))
        self.v_sl.setValue(10000); sl.addWidget(self.v_sl,0,2)
        sl.addWidget(QLabel("A"),1,0)
        self.a_sp=QDoubleSpinBox(); self.a_sp.setRange(0,self.a_max); self.a_sp.setDecimals(3)
        self.a_sp.setSingleStep(0.1); self.a_sp.setValue(1.0); self.a_sp.setSuffix(" A")
        sl.addWidget(self.a_sp,1,1)
        self.a_sl=QSlider(Qt.Orientation.Horizontal); self.a_sl.setRange(0,int(self.a_max*1000))
        self.a_sl.setValue(1000); sl.addWidget(self.a_sl,1,2)
        self.apply_btn=QPushButton("⚡ APPLY"); self.apply_btn.setStyleSheet(btn_s(self.cc))
        ab=self.apply_btn
        ab.clicked.connect(self._apply); sl.addWidget(ab,0,3,2,1); L.addWidget(sg)
        self.out_btn=QPushButton("○ OUTPUT OFF"); self.out_btn.setCheckable(True)
        self.out_btn.setStyleSheet(btn_s(RED))
        self.out_btn.clicked.connect(lambda c:(self.s_out.emit(self.mode,c),self._upd_out(c)))
        self._upd_out(False); L.addWidget(self.out_btn)
        gl=QHBoxLayout(); gl.setSpacing(4)
        self.gv=Graph(self.cc); self.ga=Graph(AMP)
        for g,t in[(self.gv,"V(t)"),(self.ga,"A(t)")]:
            gb=QGroupBox(t); gbl=QVBoxLayout(gb); gbl.setContentsMargins(4,16,4,4); gbl.addWidget(g); gl.addWidget(gb)
        L.addLayout(gl)
        self.v_sp.valueChanged.connect(self._vs); self.v_sl.valueChanged.connect(self._vsl)
        self.a_sp.valueChanged.connect(self._as_); self.a_sl.valueChanged.connect(self._asl)

    def _vs(self,v):
        if self._blk: return
        self._blk=True; self.v_sl.setValue(int(v*1000)); self._blk=False
    def _vsl(self,v):
        if self._blk: return
        self._blk=True; self.v_sp.setValue(v/1000); self._blk=False
    def _as_(self,a):
        if self._blk: return
        self._blk=True; self.a_sl.setValue(int(a*1000)); self._blk=False
    def _asl(self,a):
        if self._blk: return
        self._blk=True; self.a_sp.setValue(a/1000); self._blk=False
    def _apply(self): self.s_va.emit(self.mode,self.v_sp.value(),self.a_sp.value())
    def _upd_out(self,on):
        if on: self.out_btn.setText("● OUTPUT ON"); self.out_btn.setStyleSheet(btn_s(GREEN,True))
        else:  self.out_btn.setText("○ OUTPUT OFF"); self.out_btn.setStyleSheet(btn_s(RED))

    def refresh_theme(self):
        self.apply_btn.setStyleSheet(btn_s(self.cc))
        self._upd_out(self.out_btn.isChecked())

    def update_data(self,v,a):
        self.dv.set(v); self.da.set(a); self.dw.set(v*a)
        self.gv.push(v); self.ga.push(a)


# ── Streaming overlay window ──────────────────────────────────────────────────
class StreamOverlay(QWidget):
    """
    Floating window for streaming/screen capture.
    Appears as a separate OS window — can be captured by OBS, TikTok, etc.
    Shows CH1 and CH2 data in large, readable format.
    """
    def __init__(self,parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle("KUAIQU — Live Stream Data")
        self.setStyleSheet(f"background:{BG};")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMinimumSize(200,80)
        self.adjustSize()
        self._build()
        # AlwaysOnTop toggle
        self._ontop=False

    def _build(self):
        M=QVBoxLayout(self); M.setSpacing(4); M.setContentsMargins(10,8,10,8)
        # Title + controls
        hdr=QHBoxLayout(); hdr.setSpacing(4)
        title=QLabel("⚡ KUAIQU LIVE")
        title.setFont(QFont("Consolas",10,QFont.Weight.Bold))
        title.setStyleSheet(f"color:{VOLT};letter-spacing:2px;"); hdr.addWidget(title)
        hdr.addStretch()
        self._pin_btn=QPushButton("📌"); self._pin_btn.setFixedSize(26,22)
        self._pin_btn.setCheckable(True); self._pin_btn.setToolTip("Pin on top")
        self._pin_btn.clicked.connect(self._toggle_pin)
        self._pin_btn.setStyleSheet(f"QPushButton{{background:transparent;border:none;color:{DIM};font-size:13px;}}QPushButton:checked{{color:{VOLT};}}")
        hdr.addWidget(self._pin_btn)
        bg_btn=QPushButton("⬛"); bg_btn.setFixedSize(26,22); bg_btn.setCheckable(True)
        bg_btn.setToolTip("Black background for chroma key")
        bg_btn.clicked.connect(self._toggle_bg)
        bg_btn.setStyleSheet(f"QPushButton{{background:transparent;border:none;color:{DIM};font-size:13px;}}")
        hdr.addWidget(bg_btn); M.addLayout(hdr)
        # CH rows: label + V + A + W per channel, each metric in its own color
        def _ov_lbl(text, color, bold=True, fs=18):
            l=QLabel(text); l.setFont(QFont("Consolas",fs,QFont.Weight.Bold if bold else QFont.Weight.Normal))
            l.setStyleSheet(f"color:{color};padding:0 2px;"); return l
        # CH1 row
        r1=QHBoxLayout(); r1.setSpacing(2); r1.setContentsMargins(0,0,0,0)
        self._ov1_ch =_ov_lbl("CH 1 : ",VOLT,fs=16)
        self._ov1_v  =_ov_lbl("0.000 V",VOLT,fs=18)
        self._ov1_sep1=_ov_lbl("  |  ",DIM,bold=False,fs=16)
        self._ov1_a  =_ov_lbl("0.000 A",AMP,fs=18)
        self._ov1_sep2=_ov_lbl("  |  ",DIM,bold=False,fs=16)
        self._ov1_w  =_ov_lbl("0.000 W",WATT,fs=18)
        for w in [self._ov1_ch,self._ov1_v,self._ov1_sep1,self._ov1_a,self._ov1_sep2,self._ov1_w]:
            r1.addWidget(w)
        r1.addStretch(); M.addLayout(r1)
        # CH2 row
        r2=QHBoxLayout(); r2.setSpacing(2); r2.setContentsMargins(0,0,0,0)
        self._ov2_ch =_ov_lbl("CH 2 : ",PURPLE,fs=16)
        self._ov2_v  =_ov_lbl("0.000 V",PURPLE,fs=18)
        self._ov2_sep1=_ov_lbl("  |  ",DIM,bold=False,fs=16)
        self._ov2_a  =_ov_lbl("0.000 A",AMP,fs=18)
        self._ov2_sep2=_ov_lbl("  |  ",DIM,bold=False,fs=16)
        self._ov2_w  =_ov_lbl("0.000 W",WATT,fs=18)
        for w in [self._ov2_ch,self._ov2_v,self._ov2_sep1,self._ov2_a,self._ov2_sep2,self._ov2_w]:
            r2.addWidget(w)
        r2.addStretch(); M.addLayout(r2)

    def update_ch(self,ch,v,a):
        w=v*a
        def fmt(x): return f"{x:.3f}" if abs(x)<10 else f"{x:.2f}"
        if ch==0:
            self._ov1_v.setText(f"{fmt(v)} V")
            self._ov1_a.setText(f"{fmt(a)} A")
            self._ov1_w.setText(f"{fmt(w)} W")
        else:
            self._ov2_v.setText(f"{fmt(v)} V")
            self._ov2_a.setText(f"{fmt(a)} A")
            self._ov2_w.setText(f"{fmt(w)} W")

    def update_total(self,w):
        pass  # compact layout: no separate total line

    def refresh_theme(self):
        """Rebuild all label colors for current theme."""
        self.setStyleSheet(f"background:{BG};")
        # Header labels
        for w in self.findChildren(QLabel):
            pass  # handled per-widget below
        self._ov1_ch.setStyleSheet(f"color:{VOLT};padding:0 2px;")
        self._ov1_v.setStyleSheet(f"color:{VOLT};padding:0 2px;")
        self._ov1_sep1.setStyleSheet(f"color:{DIM};padding:0 2px;")
        self._ov1_a.setStyleSheet(f"color:{AMP};padding:0 2px;")
        self._ov1_sep2.setStyleSheet(f"color:{DIM};padding:0 2px;")
        self._ov1_w.setStyleSheet(f"color:{WATT};padding:0 2px;")
        self._ov2_ch.setStyleSheet(f"color:{PURPLE};padding:0 2px;")
        self._ov2_v.setStyleSheet(f"color:{PURPLE};padding:0 2px;")
        self._ov2_sep1.setStyleSheet(f"color:{DIM};padding:0 2px;")
        self._ov2_a.setStyleSheet(f"color:{AMP};padding:0 2px;")
        self._ov2_sep2.setStyleSheet(f"color:{DIM};padding:0 2px;")
        self._ov2_w.setStyleSheet(f"color:{WATT};padding:0 2px;")
        # Find and refresh title + pin button
        for w in self.findChildren(QLabel):
            if "KUAIQU LIVE" in (w.text() or ""):
                w.setStyleSheet(f"color:{VOLT};letter-spacing:2px;")

    def _toggle_pin(self,checked):
        flags=Qt.WindowType.Window
        if checked: flags|=Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags); self.show()

    def _toggle_bg(self,checked):
        if checked: self.setStyleSheet("background:black;")
        else:        self.setStyleSheet(f"background:{BG};")

    def closeEvent(self, event):
        """Hide instead of destroy — prevents crash in main app."""
        event.ignore()
        self.hide()

    def force_close(self):
        """Called by main window on app exit."""
        self.closeEvent = lambda e: e.accept()
        self.close()

    def force_close(self):
        """Called by main window on app exit."""
        self.closeEvent = lambda e: e.accept()
        self.close()


# ── Log panel ─────────────────────────────────────────────────────────────────
class LogPanel(QWidget):
    def __init__(self,parent=None):
        super().__init__(parent)
        L=QVBoxLayout(self); L.setContentsMargins(0,0,0,0); L.setSpacing(2)
        hdr=QHBoxLayout(); hdr.addWidget(QLabel("📋 LOG")); hdr.addStretch()
        ob=QPushButton("📂 Open file"); ob.setFixedHeight(26)
        ob.clicked.connect(self._open); hdr.addWidget(ob)
        cb=QPushButton("Clear"); cb.setFixedHeight(26)
        cb.clicked.connect(lambda:self._te.clear()); hdr.addWidget(cb)
        L.addLayout(hdr)
        self._te=QTextEdit(); self._te.setReadOnly(True); self._te.setFixedHeight(110)
        L.addWidget(self._te)

    def append(self,lv,msg):
        # Culori adaptive la tema: mai saturate pe fond deschis
        if _theme=="dark":
            colors={"debug":DIM,"info":WATT,"warning":ORANGE,"error":RED,"critical":"#FF3333"}
            ts_c=DIM; msg_c=TXT
        else:
            colors={"debug":"#606870","info":"#1A6E00","warning":"#8A4200","error":"#B01010","critical":"#CC0000"}
            ts_c="#707880"; msg_c="#1A1F2E"
        c=colors.get(lv,msg_c); ts=time.strftime("%H:%M:%S")
        self._te.append(f'<span style="color:{ts_c}">[{ts}]</span>'
                         f'<span style="color:{c}"> [{lv.upper()}]</span>'
                         f'<span style="color:{msg_c}"> {msg}</span>')
        sb=self._te.verticalScrollBar(); sb.setValue(sb.maximum())

    def _open(self):
        if sys.platform=="win32": os.startfile(LOG_PATH)
        else:
            import subprocess; subprocess.Popen(["xdg-open",LOG_PATH])


# ── Main window ───────────────────────────────────────────────────────────────
class MainWin(QMainWindow):
    _sig_conn = pyqtSignal(bool)
    _sig_log  = pyqtSignal(str,str)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("⚡ KUAIQU DUAL PSU SPPS3010-2KD — TrAx Electronic Brain v5.2")
        self.setMinimumSize(840,660); self.resize(1060,760)
        self.psu=PSUProtocol() if PROTO_OK else None
        self._dt=0.0
        self._overlay=None
        self._build()
        self._timer=QTimer()
        self._timer.timeout.connect(self._ui_update)
        self._timer.start(200)
        if self.psu:
            self.psu.on_conn  =lambda c: self._sig_conn.emit(c)
            self.psu.on_log   =lambda lv,msg: self._sig_log.emit(lv,msg)
        self._sig_conn.connect(self._on_conn)
        self._sig_log.connect(self._on_log)
        self._populate_ports()
        # Try new app icon first, fallback to TEB logo
        base=os.path.dirname(os.path.abspath(__file__))
        for ico_name in ["app_icon.ico","logo.ico"]:
            ico=os.path.join(base, ico_name)
            if os.path.exists(ico):
                self.setWindowIcon(QIcon(ico)); break

    def _build(self):
        cw=QWidget(); self.setCentralWidget(cw)
        M=QVBoxLayout(cw); M.setSpacing(4); M.setContentsMargins(8,5,8,5)

        # ── Top bar ───────────────────────────────────────────────
        tb=QHBoxLayout(); tb.setSpacing(6)
        logo_path=os.path.join(os.path.dirname(os.path.abspath(__file__)),"logo.png")
        if os.path.exists(logo_path):
            ll=QLabel()
            ll.setPixmap(QPixmap(logo_path).scaled(32,32,Qt.AspectRatioMode.KeepAspectRatio,
                                                    Qt.TransformationMode.SmoothTransformation))
            tb.addWidget(ll)
        tl=QLabel("KUAIQU DUAL PSU  SPPS3010-2KD"); tl.setFont(QFont("Consolas",11,QFont.Weight.Bold))
        tl.setStyleSheet(f"color:{VOLT};letter-spacing:2px;font-size:11px;"); tb.addWidget(tl); tb.addStretch()

        tb.addWidget(QLabel("PORT"))
        self.port_cb=QComboBox(); self.port_cb.setMinimumWidth(175); tb.addWidget(self.port_cb)
        tb.addWidget(QLabel("BAUD"))
        self.baud_cb=QComboBox(); self.baud_cb.setFixedWidth(76)
        for b in ["9600","19200","38400","57600","115200"]: self.baud_cb.addItem(b)
        tb.addWidget(self.baud_cb)

        rf=QPushButton("⟳ Ports"); rf.setMinimumWidth(84)
        rf.setToolTip("Refresh COM port list"); rf.clicked.connect(self._populate_ports)
        tb.addWidget(rf)
        self.rst_btn=QPushButton("⚠ RESET PORT"); self.rst_btn.setMinimumWidth(118)
        self.rst_btn.setStyleSheet(btn_s(ORANGE)); self.rst_btn.clicked.connect(self._reset_port)
        tb.addWidget(self.rst_btn)
        self.conn_btn=QPushButton("CONNECT"); self.conn_btn.setMinimumWidth(104)
        self.conn_btn.setStyleSheet(btn_s(GREEN)); self.conn_btn.clicked.connect(self._toggle_conn)
        tb.addWidget(self.conn_btn)
        self.led=QLabel("●"); self.led.setFont(QFont("Arial",13))
        self.led.setStyleSheet(f"color:{RED};"); tb.addWidget(self.led)
        self.conn_lbl=QLabel("Disconnected")
        self.conn_lbl.setStyleSheet(f"color:{DIM};font-size:11px;"); tb.addWidget(self.conn_lbl)
        M.addLayout(tb)

        # ── Mode buttons ──────────────────────────────────────────
        mb=QHBoxLayout(); mb.setSpacing(6); mb.addWidget(QLabel("MODE:"))
        self.mode_btns={}
        for m,lbl,c in[(MODE_INDEP,"INDEP",VOLT),(MODE_SER,"SER",ORANGE),(MODE_PAR,"PAR",GREEN)]:
            b=QPushButton(f"  {lbl}  "); b.setCheckable(True); b.setStyleSheet(btn_s(c))
            b.clicked.connect(lambda _,md=m,bc=c:self._switch_mode(md,bc))
            self.mode_btns[m]=b; mb.addWidget(b)
        mb.addStretch()
        # Stream overlay button
        self.ov_btn=QPushButton("📺 STREAM OVERLAY"); self.ov_btn.setMinimumWidth(148)
        self.ov_btn.setStyleSheet(btn_s(PURPLE))
        self.ov_btn.setToolTip("Open floating window for OBS/TikTok capture")
        self.ov_btn.clicked.connect(self._toggle_overlay)
        mb.addWidget(self.ov_btn)
        self._theme_btn=QPushButton("☀ LIGHT"); self._theme_btn.setFixedWidth(84)
        self._theme_btn.setStyleSheet(btn_s(DIM))
        self._theme_btn.clicked.connect(self._toggle_theme)
        mb.addWidget(self._theme_btn)
        self.mode_btns[MODE_INDEP].setChecked(True)
        self.mode_btns[MODE_INDEP].setStyleSheet(btn_s(VOLT,True))
        M.addLayout(mb)

        # ── Channel stack ─────────────────────────────────────────
        self.stack=QStackedWidget(); M.addWidget(self.stack,1)

        # INDEP: BOTH channels get IDENTICAL frame style (same border weight/style, diff color)
        iw=QWidget(); il=QHBoxLayout(iw); il.setSpacing(8)
        self.ch_panels=[ChPanel(0),ChPanel(1)]
        self._ch_frame_refs=[]  # refs to outer frame QGroupBoxes for theme refresh
        for i,cp in enumerate(self.ch_panels):
            fc=CH_CLR[i]
            frm=QGroupBox(f"CHANNEL {i+1}")
            frm.setObjectName(f"ch{i}frame")
            frm.setStyleSheet(ch_frame_style(fc, f"ch{i}frame"))
            self._ch_frame_refs.append(frm)
            fl=QVBoxLayout(frm); fl.setContentsMargins(6,22,6,6); fl.addWidget(cp)
            il.addWidget(frm)
            cp.s_va.connect(lambda ch,v,a: self.psu and self.psu.connected and self.psu.set_va(ch,v,a))
            cp.s_out.connect(lambda ch,on: self.psu and self.psu.connected and self.psu.set_output(ch,on))
        self.stack.addWidget(iw)

        # SER
        sw=QWidget(); sl2=QVBoxLayout(sw); sl2.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.ser_panel=SerParPanel(MODE_SER)
        self.ser_panel.s_va.connect(lambda m,v,a:self.psu and self.psu.connected and self.psu.set_va_serpar(v,a,m))
        self.ser_panel.s_out.connect(self._on_sp_out)
        sl2.addWidget(self.ser_panel); self.stack.addWidget(sw)

        # PAR
        pw=QWidget(); pl2=QVBoxLayout(pw); pl2.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.par_panel=SerParPanel(MODE_PAR)
        self.par_panel.s_va.connect(lambda m,v,a:self.psu and self.psu.connected and self.psu.set_va_serpar(v,a,m))
        self.par_panel.s_out.connect(self._on_sp_out)
        pl2.addWidget(self.par_panel); self.stack.addWidget(pw)

        # ── Log panel ─────────────────────────────────────────────
        self.log_panel=LogPanel(); self.log_panel.setVisible(False); M.addWidget(self.log_panel)

        # ── Status bar ────────────────────────────────────────────
        sb=QHBoxLayout()
        self.pwr_lbl=QLabel("Total: 0.000 W")
        self.pwr_lbl.setStyleSheet(f"color:{WATT};font-weight:bold;font-size:12px;")
        sb.addWidget(self.pwr_lbl); sb.addStretch()
        self.log_btn=QPushButton("📋 LOG"); self.log_btn.setFixedSize(70,20)
        self.log_btn.setCheckable(True)
        self._refresh_log_btn_style()
        self.log_btn.clicked.connect(lambda c:self.log_panel.setVisible(c)); sb.addWidget(self.log_btn)
        self._brand=QLabel("TrAx Electronic Brain 2026")
        self._brand.setStyleSheet(f"color:{DIM};font-size:11px;font-weight:bold;letter-spacing:2px;")
        sb.addWidget(self._brand)

        M.addLayout(sb)
        # Specs row
        specs_row=QHBoxLayout(); specs_row.setContentsMargins(2,0,2,2)
        self._s1=QLabel("  Output Voltage:  INDEP 0–30V | SER 0–60V | PAR 0–30V")
        self._s1.setStyleSheet(f"color:{TXT};font-size:11px;font-weight:bold;")
        self._s2=QLabel("   ·   Output Current:  INDEP 0–10A | SER 0–10A | PAR 0–20A")
        self._s2.setStyleSheet(f"color:{TXT};font-size:11px;font-weight:bold;")
        specs_row.addWidget(self._s1); specs_row.addWidget(self._s2); specs_row.addStretch()
        M.addLayout(specs_row)
        self._fps_t=time.time()
        self._mode_switch_ts=0.0  # timestamp of last mode switch
        self._led_blink=0
        self._last_rx=0  # last seen psu._rx_count for RX-based LED blink

    def _refresh_log_btn_style(self):
        self.log_btn.setStyleSheet(
            f"QPushButton{{background:{PANEL};border:1px solid {BORDER};color:{DIM};"
            f"border-radius:3px;font-size:10px;}}"
            f"QPushButton:checked{{color:{WATT};border-color:{WATT};}}")

    def _toggle_theme(self):
        global _theme
        t = "light" if _theme=="dark" else "dark"
        _apply_theme(t)
        QApplication.instance().setStyleSheet(_build_style())

        # 1. Theme button + overlay + log
        self._theme_btn.setText("🌙 DARK" if t=="light" else "☀ LIGHT")
        self._theme_btn.setStyleSheet(btn_s(DIM))
        self.ov_btn.setStyleSheet(btn_s(PURPLE))
        self._refresh_log_btn_style()
        # Refresh log panel background + clear old colored text
        self.log_panel._te.setStyleSheet(
            f"background:{'#050A0E' if t=='dark' else '#F8FAFC'};"
            f"color:{TXT};border:1px solid {BORDER};"
            f"font-family:'Consolas','Courier New',monospace;font-size:10px;")
        self.log_panel._te.clear()
        self.log_panel.append("info", f"Tema schimbata: {t.upper()}")

        # 2. Top bar buttons
        self.rst_btn.setStyleSheet(btn_s(ORANGE))
        self.conn_btn.setStyleSheet(
            btn_s(RED,minw=104) if self.psu and self.psu.connected
            else btn_s(GREEN,minw=104))

        # 3. Mode buttons
        cur_mode = self.psu.mode if (self.psu and self.psu.connected) else MODE_INDEP
        for m,b in self.mode_btns.items():
            c=[VOLT,ORANGE,GREEN][[MODE_INDEP,MODE_SER,MODE_PAR].index(m)]
            b.setStyleSheet(btn_s(c, m==cur_mode))

        # 4. Channel panels — APPLY, OUTPUT, memory buttons, BigNum
        for cp in self.ch_panels:
            cp.refresh_theme()
            cp.dv.update(); cp.da.update(); cp.dw.update()

        # 5. SER/PAR panels
        for panel in [self.ser_panel, self.par_panel]:
            panel.refresh_theme()
            panel.dv.update(); panel.da.update()

        # 6. Channel frames (QGroupBox borders with BG in title)
        for i,frm in enumerate(self._ch_frame_refs):
            frm.setStyleSheet(ch_frame_style(CH_CLR[i], f"ch{i}frame"))
        self.ser_panel.setStyleSheet(ch_frame_style(ORANGE, "ser"))
        self.par_panel.setStyleSheet(ch_frame_style(GREEN,  "par"))

        # 7. Status bar: power label, specs, brand, conn label
        self.pwr_lbl.setStyleSheet(f"color:{WATT};font-weight:bold;font-size:12px;")
        self._s1.setStyleSheet(f"color:{TXT};font-size:11px;font-weight:bold;")
        self._s2.setStyleSheet(f"color:{TXT};font-size:11px;font-weight:bold;")
        self._brand.setStyleSheet(f"color:{DIM};font-size:11px;font-weight:bold;letter-spacing:2px;")
        self.conn_lbl.setStyleSheet(f"color:{DIM};font-size:11px;")

        # 8. Overlay (daca e vizibil)
        if self._overlay:
            try: self._overlay.refresh_theme()
            except: pass

        # 9. All Graph widgets + BigNum (read PANEL dynamically)
        for w in QApplication.instance().allWidgets():
            if isinstance(w, Graph):
                w._dirty=True; w.update()
            elif isinstance(w, BigNum):
                w.update()

    def _toggle_overlay(self):
        if self._overlay is None:
            self._overlay=StreamOverlay()
        if self._overlay.isVisible():
            self._overlay.hide()
        else:
            self._overlay.show()
            self._overlay.raise_()

    def _on_sp_out(self,mode,on):
        if self.psu and self.psu.connected:
            QTimer.singleShot(0,lambda:self.psu.set_output_serpar(mode,on))

    def _switch_mode(self,mode,_):
        import logging as _lg; _lg.getLogger("PSU").info(f"UI: switch mode → {MODE_NAMES.get(mode,mode)}")
        try:
            for m,b in self.mode_btns.items():
                b.setChecked(m==mode)
                c=[VOLT,ORANGE,GREEN][[MODE_INDEP,MODE_SER,MODE_PAR].index(m)]
                b.setStyleSheet(btn_s(c,m==mode))
            self.stack.setCurrentIndex({MODE_INDEP:0,MODE_SER:1,MODE_PAR:2}[mode])
        except Exception as e:
            _lg.getLogger("PSU").error(f"_switch_mode UI update: {e}")
        # Reset output buttons to OFF (PSU stops output on mode change)
        for panel in self.ch_panels + [self.ser_panel, self.par_panel]:
            try:
                panel.out_btn.blockSignals(True)
                panel.out_btn.setChecked(False)
                panel._upd_out(False)
            except Exception: pass
            finally:
                try: panel.out_btn.blockSignals(False)
                except: pass
        if self.psu and self.psu.connected:
            # Skip if PSU is already in this mode — avoids magic sequence spike
            if self.psu.mode == mode:
                return
            for ch in range(2): self.psu.ch[ch].output = False
            self.psu.sp_st.output = False
            self._mode_switch_ts = time.time()
            m2=mode
            QTimer.singleShot(0, lambda m=m2: self.psu.set_mode(m))
            _lg.getLogger("PSU").info(f"UI: set_mode({MODE_NAMES.get(mode,mode)}) queued")

    def _ui_update(self):
        """QTimer 200ms — pulls PSU state directly, no cross-thread signals."""
        try:
            now=time.time()
            if not(self.psu and self.psu.connected):
                self._dt+=0.12; t=self._dt
                v1=5+0.4*math.sin(t); a1=0.5+0.1*math.sin(t*2)
                v2=12+0.3*math.sin(t+1.5); a2=0.1+0.02*math.sin(t*3)
                self.ch_panels[0].update_data(v1,a1,0,False)
                self.ch_panels[1].update_data(v2,a2,0,False)
                self.pwr_lbl.setText(f"Total: {v1*a1+v2*a2:.3f} W  [DEMO]")
                if self._overlay and self._overlay.isVisible():
                    try:
                        self._overlay.update_ch(0,v1,a1); self._overlay.update_ch(1,v2,a2)
                        self._overlay.update_total(v1*a1+v2*a2)
                    except Exception: pass
                return
            self._refresh()
        except Exception as e:
            emsg=str(e)
            if not hasattr(self,'_ui_errs'): self._ui_errs=set()
            if emsg not in self._ui_errs:
                self._ui_errs.add(emsg)
                import logging; logging.getLogger("PSU").error(f"UI: {emsg}")

    def _refresh(self):
        if not(self.psu and self.psu.connected): return
        # Blink LED only when new RX data arrived from PSU since last check
        rx = self.psu._rx_count
        if rx != self._last_rx:
            self._last_rx = rx
            self._led_blink ^= 1
            self.led.setStyleSheet(f"color:{GREEN};" if self._led_blink else f"color:{GREEN}44;")
        mode=self.psu.mode
        # Grace period: 1.5s after mode switch, show output as OFF
        # PSU register may still report old state before poll confirms new state
        _grace = (time.time() - self._mode_switch_ts) < 1.5
        if mode==MODE_INDEP:
            for i in range(2):
                c=self.psu.ch[i]
                out = False if _grace else c.output
                self.ch_panels[i].update_data(c.act_v,c.act_a,c.cc_cv,out)
            p=sum(self.psu.ch[i].act_v*self.psu.ch[i].act_a for i in range(2))
            self.pwr_lbl.setText(f"Total: {p:.3f} W")
            if self._overlay and self._overlay.isVisible():
                for i in range(2):
                    self._overlay.update_ch(i,self.psu.ch[i].act_v,self.psu.ch[i].act_a)
                self._overlay.update_total(p)
        elif mode in(MODE_SER,MODE_PAR):
            st=self.psu.sp_st
            panel=self.ser_panel if mode==MODE_SER else self.par_panel
            panel.update_data(st.act_v,st.act_a)
            self.pwr_lbl.setText(f"Total: {st.act_v*st.act_a:.3f} W  [{MODE_NAMES[mode]}]")
            # SER/PAR: derive output from voltage, but OFF during grace period
            phys_on = False if _grace else (st.act_v > 0.1)
            if panel.out_btn.isChecked() != phys_on:
                panel.out_btn.blockSignals(True)
                panel.out_btn.setChecked(phys_on)
                panel._upd_out(phys_on)
                panel.out_btn.blockSignals(False)
            if self._overlay and self._overlay.isVisible():
                self._overlay.update_ch(0,st.act_v,st.act_a)
                self._overlay.update_ch(1,st.act_v,st.act_a)
                self._overlay.update_total(st.act_v*st.act_a)

    @pyqtSlot(bool)
    def _on_conn(self,connected):
        if connected:
            self.led.setStyleSheet(f"color:{GREEN};"); self.conn_lbl.setText("Connected")
            self.conn_btn.setText("DISCONNECT"); self.conn_btn.setStyleSheet(btn_s(RED,minw=104))
        else:
            self.led.setStyleSheet(f"color:{RED};"); self._led_blink=0; self.conn_lbl.setText("Disconnected")
            self.conn_btn.setText("CONNECT"); self.conn_btn.setStyleSheet(btn_s(GREEN,minw=104))

    @pyqtSlot(str,str)
    def _on_log(self,lv,msg): self.log_panel.append(lv,msg)

    def _populate_ports(self):
        self.port_cb.clear()
        if self.psu:
            for dev,desc in self.psu.list_ports():
                self.port_cb.addItem(f"{dev}  {desc[:22]}",dev)
        else:
            self.port_cb.addItem("COM7  USB-SERIAL","COM7")
        for i in range(self.port_cb.count()):
            t=self.port_cb.itemText(i).upper()
            if "USB-SERIAL" in t or "Silicon Labs" in t or "FTDI" in t or "CP210" in t: self.port_cb.setCurrentIndex(i); break

    def _get_port(self): return self.port_cb.currentData() or self.port_cb.currentText().split()[0]
    def _get_baud(self): return int(self.baud_cb.currentText())

    def _toggle_conn(self):
        if not self.psu: QMessageBox.information(self,"Demo","pyserial not installed"); return
        if self.psu.connected:
            self.psu.disconnect()
        else:
            ok,msg=self.psu.connect(self._get_port(),self._get_baud())
            if not ok:
                dlg=QMessageBox(self); dlg.setWindowTitle("Connection error")
                dlg.setIcon(QMessageBox.Icon.Warning)
                dlg.setText(f"<b>Cannot connect to {self._get_port()}</b><br><br>"
                             f"{msg.replace(chr(10),'<br>')}<br><br>"
                             "If the port is locked: <b>⚠ RESET PORT</b>")
                dlg.exec()

    def _reset_port(self):
        port=self._get_port(); baud=self._get_baud()
        self.conn_lbl.setText("Resetting..."); QApplication.processEvents()
        if not self.psu: return
        ok,msg=self.psu.reset_port(port,baud)
        if not ok:
            dlg=QMessageBox(self); dlg.setWindowTitle("Port reset failed")
            dlg.setIcon(QMessageBox.Icon.Warning)
            dlg.setText(
                f"<b>Port {port} could not be reset.</b><br><br>"
                "<b>Fix via Device Manager:</b><br>"
                "1. Device Manager → Ports (COM &amp; LPT)<br>"
                f"2. Right-click → USB-Serial ({port})<br>"
                "3. Properties → Port Settings<br>"
                "4. <b>Bits per second: 9600 → 4800 → OK</b><br>"
                "5. <b>Bits per second: 4800 → 9600 → OK</b><br>"
                "6. Press CONNECT<br><br>"
                "OR: Unplug and reconnect the USB cable."
            ); dlg.exec()

    def closeEvent(self, e):
        """Shutdown: sends REMOTE=0 to PSU synchronously then closes async."""
        if self._overlay:
            try: self._overlay.force_close()
            except:
                try: self._overlay.close()
                except: pass
        if self.psu and self.psu.connected:
            # Send REMOTE=0 synchronously — guarantees PSU releases panel
            # before process exits, even without explicit Disconnect press
            try:
                from protocol import w6, R
                port = self.psu.port
                if port and port.is_open:
                    # Turn off outputs, then release remote control
                    port.write(w6(self.psu.slave, R.OUT1, 1))
                    port.write(w6(self.psu.slave, R.OUT2, 1))
                    import time as _t; _t.sleep(0.04)
                    port.write(w6(self.psu.slave, R.REMOTE, 0))
                    port.write(w6(self.psu.slave, R.REMOTE, 0))
                    _t.sleep(0.04)
            except: pass
            try: self.psu.disconnect()
            except: pass
        try:
            from protocol import _queue_listener
            _queue_listener.stop()
        except: pass
        e.accept()


def main():
    def handle_exc(et,ev,tb):
        import logging
        logging.getLogger("PSU").critical(
            "CRASH:\n"+"".join(traceback.format_exception(et,ev,tb)))
        sys.__excepthook__(et,ev,tb)
    sys.excepthook=handle_exc
    signal.signal(signal.SIGINT,signal.SIG_DFL)
    app=QApplication(sys.argv); app.setStyle("Fusion"); app.setStyleSheet(STYLE)
    base=os.path.dirname(os.path.abspath(__file__))
    for ico_name in ["app_icon.ico","logo.ico"]:
        ico=os.path.join(base,ico_name)
        if os.path.exists(ico):
            app.setWindowIcon(QIcon(ico)); break
    win=MainWin(); win.show(); sys.exit(app.exec())

if __name__=="__main__": main()
