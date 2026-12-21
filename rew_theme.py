"""Motyw 01. Style działają w obrębie interpretera bieżącej aplikacji."""
import ctypes
import os
import tkinter as tk
from tkinter import ttk, font

PAPER = "#ffffff"
BACK = "#f4f6f9"
INK = "#24374a"
SUB = "#506275"
BLUE = "#285f95"
LINE = "#dbe3eb"
HINT = "#fffbf2"
EDGE = "#cd963d"


def high_contrast():
    if os.name != "nt":
        return False
    class Settings(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint), ("flags", ctypes.c_uint), ("scheme", ctypes.c_void_p)]
    flags = Settings()
    flags.size = ctypes.sizeof(flags)
    return bool(ctypes.windll.user32.SystemParametersInfoW(0x42, flags.size, ctypes.byref(flags), 0)
                and flags.flags & 1)


def install(root):
    family = root.font_family = "Segoe UI" if os.name == "nt" else "DejaVu Sans"
    for name in ("TkDefaultFont","TkTextFont","TkMenuFont","TkHeadingFont"):
        font.nametofont(name).configure(family=family, size=10)
    s = ttk.Style(root)
    root.contrast = high_contrast()
    s.configure("Treeview",rowheight=round(27*root.ui_scale))
    if root.contrast:
        root.paper,root.back,root.hint,root.edge = "SystemWindow","SystemButtonFace","SystemWindow","SystemWindowText"
        return
    root.paper,root.back,root.hint,root.edge = PAPER,BACK,HINT,EDGE
    s.theme_use("clam")
    root.configure(background=BACK)
    for name in ("TFrame","TLabel","TCheckbutton","TRadiobutton","TLabelframe","TLabelframe.Label"):
        s.configure(name,background=PAPER,foreground=INK,bordercolor=LINE,lightcolor=PAPER,darkcolor=PAPER)
    for name in ("Top.TFrame","Top.TLabel"):
        s.configure(name,background=BACK,foreground=SUB)
    s.configure("Brand.Top.TLabel",font=(family,12,"bold"),foreground=INK)
    s.configure("Heading.TLabel",font=(family,14,"bold"))
    s.configure("Guide.TFrame",background=HINT)
    s.configure("Guide.TLabel",background=HINT,foreground=SUB)
    s.configure("GuideTitle.TLabel",background=HINT,foreground=INK,font=(family,12,"bold"))
    s.configure("TNotebook",background=BACK,borderwidth=0,tabmargins=(0,0,0,0))
    s.configure("TNotebook.Tab",font=(family,10),padding=(15,8),foreground=SUB,focuscolor=BLUE)
    s.map("TNotebook.Tab",foreground=[("selected","#1c507e"),("active",BLUE)],
          expand=[("selected",(0,0,0,0))])
    # Dziewięć pól obrazu skaluje środek, pozostawiając krawędzie zakładki ostre.
    def tile(bg,active=False):
        img=tk.PhotoImage(master=root,width=18,height=13)
        img.put(bg,to=(0,0,18,13))
        if active:
            img.put(LINE,to=(0,2,1,13))
            img.put(LINE,to=(17,2,18,13))
            img.put("#3978b1",to=(3,0,15,2))
        return img
    normal,active,hover = root.tab_tiles = tile(BACK),tile(PAPER,True),tile("#eaf0f6")
    s.element_create("Jasne.tab","image",normal,("selected",active),("active",hover),border=5,sticky="nsew")
    s.layout("TNotebook.Tab",[("Jasne.tab",dict(sticky="nswe",children=[
        ("Notebook.padding",dict(sticky="nswe",children=[
            ("Notebook.focus",dict(sticky="nswe",children=[("Notebook.label",dict(sticky="nswe"))]))]))]))])
    for name in ("TButton","TMenubutton","TCombobox","TEntry"):
        s.configure(name,background=PAPER,foreground=BLUE if "utton" in name else INK,fieldbackground=PAPER,
                    bordercolor=LINE,lightcolor=PAPER,darkcolor=PAPER,focuscolor=BLUE,relief="flat",padding=(7,5))
        s.map(name,background=[("active","#eef5fb"),("!disabled",PAPER)],
              foreground=[("disabled","#697789")],bordercolor=[("focus",BLUE),("active","#91abc3")])
    for name in ("Primary.TButton","PlanMain.TButton"):
        s.configure(name,padding=(13,8),focuscolor="white",font=(family,10,"bold"))
        s.map(name,foreground=[("disabled",SUB),("!disabled","white")],
              **{prop:[("disabled",LINE),("active","#1b5082"),("!disabled",BLUE)]
                 for prop in ("bordercolor","background","lightcolor","darkcolor")})
    s.configure("PlanHead.TLabel",font=(family,10,"bold"),background="#f5f8fb",foreground=SUB)
    s.configure("PlanLegend.TLabel",foreground="#22674f")
    s.configure("PlanSaved.TButton",font=(family,12,"bold"),padding=(4,2))
    s.configure("Link.TButton",padding=(6,4),borderwidth=0)
    s.configure("Treeview",rowheight=round(28*root.ui_scale),background=PAPER,fieldbackground=PAPER,
                foreground=INK,bordercolor=LINE,lightcolor=PAPER,darkcolor=PAPER)
    s.map("Treeview",background=[("selected","#e5f0fa")],foreground=[("selected","#124670")])
    s.configure("Treeview.Heading",background="#f6f8fa",foreground=SUB,font=(family,10),
                bordercolor="#f6f8fa",lightcolor="#f6f8fa",darkcolor=LINE,padding=(3,5))
    for name,bg,fg in (("PlanSaved","#edf7f3","#22674f"),("PlanNow","#fff2d6","#80500f"),
                       ("PlanWait","#edf4fb",BLUE)):
        s.configure(name+".TButton",background=bg,foreground=fg,bordercolor=bg,lightcolor=bg,darkcolor=bg)
        s.map(name+".TButton",background=[("active","#dae7f4"),("!disabled",bg)],foreground=[("!disabled",fg)])

    s.configure("TNotebook",bordercolor=LINE,lightcolor=PAPER,darkcolor=LINE)
    s.map("TCombobox",fieldbackground=[("readonly",PAPER),("disabled",BACK)],selectbackground=[("!focus",PAPER)],selectforeground=[("!focus",INK)])
    s.configure("TScrollbar",background="#e2e8ef",troughcolor=BACK,arrowcolor=SUB,bordercolor=BACK,
                darkcolor=BACK,lightcolor=BACK,arrowsize=12)
    s.configure("TSeparator",background=LINE,lightcolor=LINE,darkcolor=LINE,bordercolor=LINE)
