import importlib as _importlib


class _LazyModule:
    """Zero-cost lazy module proxy: defers heavy dialog/AI/TTS imports until first attribute access."""
    __slots__ = ('_name', '_mod')

    def __init__(self, name):
        object.__setattr__(self, '_name', name)
        object.__setattr__(self, '_mod', None)

    def _load(self):
        mod = object.__getattribute__(self, '_mod')
        if mod is None:
            mod = _importlib.import_module(object.__getattribute__(self, '_name'))
            object.__setattr__(self, '_mod', mod)
        return mod

    def __getattr__(self, item):
        return getattr(self._load(), item)


import branding_manager
voice_studio = _LazyModule('voice_studio')
import themes
import icons
import icon_system
import header
import media_library
import playback_engine
import playback_controller
import smart_play_widget
import notices
export_dialog = _LazyModule('export_dialog')
import timeline
import timeline_context
stt_studio = _LazyModule('stt_studio')
import font_manager
import gemini_provider
gemini_settings_dialog = _LazyModule('gemini_settings_dialog')
chatgpt_oauth_provider = _LazyModule('chatgpt_oauth_provider')
chatgpt_account_dialog = _LazyModule('chatgpt_account_dialog')
import performance_engine
import ai_runtime_core
import hardware_manager
subtitle_style_panel = _LazyModule('subtitle_style_panel')
import subtitle_renderer
blur_engine = _LazyModule('blur_engine')
blur_panel = _LazyModule('blur_panel')
color_engine = _LazyModule('color_engine')
color_panel = _LazyModule('color_panel')
sub_remover_panel = _LazyModule('sub_remover_panel')
import realtime_audio_mixer
workspace_reset = _LazyModule('workspace_reset')
ai_recovery_engine = _LazyModule('ai_recovery_engine')
ai_recovery_dialog = _LazyModule('ai_recovery_dialog')
digital_startup = _LazyModule('digital_startup')
system_resource_manager = _LazyModule('system_resource_manager')
system_center_dialog = _LazyModule('system_center_dialog')
import ui_perf_monitor
import crash_logger
import session_recovery
from bisect import bisect_right
from collections import OrderedDict
import tkinter as tk
from tkinter import ttk,font,filedialog as fd,messagebox as mb,colorchooser,simpledialog
from pathlib import Path
import json,time,threading,queue,subprocess,tempfile,os,sys,math,shutil
from copy import deepcopy
import studio_core as C
from studio_core import L,E,TRACKS,TEXT,clip,subtitles
try:
    from PIL import Image as _PILImage, ImageTk as _PILImageTk
except Exception:
    _PILImage = None; _PILImageTk = None

globals().update(themes.palette(themes.DEFAULT,{}))
colors=dict(zip(TRACKS,['#205b99','#a75b1c','#7540aa','#a34170','#944052','#524391','#28567c','#147458','#355368','#2d6f71']))

def _tm(w):
    if w is None:return None
    try:
        top=w.winfo_toplevel()
        tm=getattr(top,'_theme_manager',None)
        if tm is not None:return tm
        cur=top.master
        while cur is not None:
            tm=getattr(cur,'_theme_manager',None)
            if tm is not None:return tm
            cur=getattr(cur,'master',None)
    except Exception:pass
    return None

def _bg_role(p,bg):
    if isinstance(bg,str) and bg in themes.palette(themes.DEFAULT):return bg
    if bg is None:return getattr(p,'_bg_role','main_panel_bg')
    return None

def box(p,side='top',fill='x',expand=False,bg=None,**kw):
    tm=_tm(p)
    role=_bg_role(p,bg)
    col=tm.get(role) if (tm and role) else (bg or PANEL)
    f=tk.Frame(p,bg=col,**kw);f._bg_role=role or 'main_panel_bg'
    if tm and role:tm.register(f,bg=role)
    f.pack(side=side,fill=fill,expand=expand);return f

def label(p,s='',color=None,size=10,bold=False,side='left',**kw):
    tm=_tm(p);bg_r=getattr(p,'_bg_role','main_panel_bg')
    fg_r=color if (isinstance(color,str) and tm and color in tm.colors) else None
    if fg_r is None and color is None:fg_r='text_primary'
    elif fg_r is None and tm:
        for rk in ('accent','text_primary','text_secondary','text_muted','status_ok','status_info','status_warn','status_err'):
            if color==tm.colors[rk]:fg_r=rk;break
    fg_c=tm.get(fg_r) if (tm and fg_r) else (color or FG)
    bg_c=tm.get(bg_r) if tm else p['bg']
    w=tk.Label(p,text=s,fg=fg_c,bg=bg_c,font=('Segoe UI',-size-2,'bold' if bold else 'normal'),anchor='w',**kw)
    if tm:tm.register(w,bg=bg_r,**({'fg':fg_r} if fg_r else {}))
    w.pack(side=side,padx=5,pady=3);return w

def btn(p,s,f,active=False,side='left',**kw):
    tm=_tm(p);bg_r=getattr(p,'_bg_role','main_panel_bg')
    if active:
        bg_c=tm.get('accent') if tm else RED
        fg_c=tm.get('active_button_text') if tm else INK
        abg_c=tm.get('accent_hover') if tm else HOVER
        afg_c=fg_c
    else:
        bg_c=tm.get(bg_r) if tm else p['bg']
        fg_c=tm.get('button_text') if tm else FG
        abg_c=tm.get('hover_bg') if tm else HOVER
        afg_c=tm.get('text_primary') if tm else FG
    w=tk.Button(p,text=s,command=f,bg=bg_c,fg=fg_c,bd=0,highlightthickness=0,padx=7,pady=4,activebackground=abg_c,activeforeground=afg_c,cursor='hand2',**kw)
    if tm:
        if active:tm.register(w,bg='accent',fg='active_button_text',activebackground='accent_hover',activeforeground='active_button_text')
        else:tm.register(w,bg=bg_r,fg='button_text',activebackground='hover_bg',activeforeground='text_primary')
    icons.decorate(w,s)
    w.pack(side=side,padx=2,pady=2,fill='x' if side=='top' else 'none');return w

def entry(p,v,n=12):
    tm=_tm(p)
    e=tk.Entry(p,textvariable=v,bg=tm.get('input_bg') if tm else FIELD,fg=tm.get('text_primary') if tm else FG,bd=0,insertbackground=tm.get('text_primary') if tm else FG,highlightthickness=1,highlightbackground=tm.get('input_border') if tm else FIELD,highlightcolor=tm.get('focus_border') if tm else BLUE,width=n)
    if tm:tm.register(e,bg='input_bg',fg='text_primary',insertbackground='text_primary',highlightbackground='input_border',highlightcolor='focus_border')
    e.pack(side='left',fill='x',expand=True,padx=4,pady=4,ipady=4);return e

def clear(p):
    tm=_tm(p)
    for w in p.winfo_children():
        if tm:tm.unregister(w)
        w.destroy()
def value(s):return tk.StringVar(value=str(s))
def combo(p,v,opts,width=12,free=False):
    w=ttk.Combobox(p,textvariable=v,values=opts,width=width,state='normal' if free else 'readonly')
    w.pack(side='left',fill='x',expand=True,padx=4,pady=4);return w
def clock(ms):return E.stamp(int(ms))[3:8] if ms<3600000 else E.stamp(int(ms))[:8]
def pop(root,name):
    tm=_tm(root)
    p=tk.Toplevel(root,bg=tm.get('modal_bg') if tm else PANEL);p.title('TunVN   /   '+name);p.transient(root)
    p._bg_role='modal_bg'
    if tm:
        p._theme_manager=tm
        tm.register(p,bg='modal_bg')
        tm.track_window(p)
    p.geometry('+%d+%d'%(root.winfo_rootx()+max(5,root.winfo_width()//2-240),root.winfo_rooty()+80))
    f=box(p,fill='both',expand=True,bg='modal_bg',padx=14,pady=12);label(box(f,bg='modal_bg'),name,'text_primary',15,True);return p,f
def task(fn):threading.Thread(target=fn,daemon=True).start()
def proc(args,**kw):return subprocess.Popen(args,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),**kw)
class Studio:
 def __init__(self,r,on_step=None):
    def _emit_step(s_num, frac=0.0):
        if on_step is not None:
            try:on_step(s_num, frac)
            except Exception:pass
    _emit_step(2, 0.15)
    self.r=r
    self.tm=themes.ThemeManager(r)
    r._theme_manager=self.tm
    self.brand=branding_manager.BrandingManager(r,self.tm)
    r._branding_manager=self.brand
    self.brand.apply_window_icon(r)
    self.icon_mgr=icon_system.IconManager(r,self.tm)
    r._icon_manager=self.icon_mgr
    _emit_step(2, 0.90)
    self.ui_perf_prefs=ui_perf_monitor.load_ui_perf_prefs()
    self.ui_diag=ui_perf_monitor.UIPerfDiagnostics(self.ui_perf_prefs)
    if self.ui_perf_prefs.get('disable_all_fx',False):
        self.icon_mgr.cfg['hover_effect']=False
    self._panel_pages={}
    self._right_tab_btns={}
    self._right_static_pages={}
    self._right_scroll_y={}
    self._last_insp_sig=None
    self._last_view_size=None
    self._last_tl_size=None
    self._last_rail_fit=None
    self._tl_text_ids={}
    self._ass_sync_timer=None
    self.theme_name=self.theme=self.tm.name
    self.custom=self.tm.custom
    self.palette=self.tm.colors
    globals().update(self.palette)
    r.title(f'{branding_manager.APP_NAME} — Untitled Project')
    r.configure(bd=0,highlightthickness=0)
    self.tm.register(r,bg='window_top_edge')
    r.geometry(f'{min(1800,r.winfo_screenwidth()-20)}x{min(930,r.winfo_screenheight()-70)}')
    r.minsize(1100,640);r.option_add('*Font',f'{{{self.tm.font_family}}} -{self.tm.font_size}')
    self.tm.apply_ttk();self.widget_styles();self.tm.track_window(r)
    self.m=dict(clips=[],dur=10000,hidden=[],locked=[],file='',audio='',w=0,h=0,fps=25,context='')
    self.session_id=workspace_reset.new_session_id()
    self.at=0;self.sel=None;self.ids=set();self.undo=[];self.redo=[];self.media=[];self.q=queue.Queue()
    self.epoch=0;self.playing=False;self.procs=[];self.snap=True;self.zoom=1;self.busy=False;self.thumb={};self.thumb_raw={};self.thumb_scaled={};self.wave={};self.link=True;self.ripple=False
    try:
        self._px_per_cm=float(self.r.winfo_fpixels('1c'))
    except Exception:
        self._px_per_cm=96.0/2.54
    self.track_heights=timeline.cm_track_heights(self._px_per_cm)
    self.tracks_collapsed=False
    self.v1_height_mode='Compact'
    self.wave_show=True;self.wave_opacity=0.62;self.wave_height_pct=0.28;self.wave_pos_mode='bottom';self.wave_pos_y=1.0;self.wave_color='';self.thumb_mode='Fill'
    self.v1_edit_mode='video'
    self._wave_refs=[];self._track_resize=None;self._wave_zones=[];self._wave_drag=None;self._gain_tip_ids=[]
    self._marquee=None;self._marquee_scroll_after=None
    self.defaults=gemini_provider.ApiCredentialStore.load_defaults()
    self.keys=gemini_provider.ApiCredentialStore.load_all_keys()
    self.tab='Thuộc tính';self.layer='S2';self.change=None;self.drag=None
    self.gemini_registry=gemini_provider.GeminiModelRegistry()
    _gkey=self.keys.get('Gemini','')
    self.gemini=gemini_provider.GeminiProvider(api_key=_gkey,registry=self.gemini_registry)
    self.chatgpt=chatgpt_oauth_provider.ChatGPTAccountProvider()
    import translation_repair_engine as _TRE
    self.inline_toast=_TRE.InlineToastNotification(self)
    self.trans_repair=_TRE.SmartTranslationRepairController(self)
    self.defaults.setdefault('Gemini',self.gemini_registry.task_models.get('translation','gemini-helium'))
    self.defaults.setdefault('OpenAI','gpt-4o-mini')
    if not self.defaults.get('provider'):
        self.defaults['provider']='Gemini' if _gkey or not self.keys.get('OpenAI') else 'OpenAI'
    _emit_step(3, 0.20)
    self.fonts=font_manager.list_real_fonts(r)
    _emit_step(3, 0.95)
    self.style_scope=subtitle_style_panel.load_style_scope()  # 'current' | 'from_current' | 'track' | 'selected'
    self.last_style_sync_msg=''
    self._insp_sync_lbl=None
    self.style_clipboard=None
    def _safe_tk_exception(exc_type, exc_val, exc_tb):
        crash_logger.log_exception('TK_CALLBACK_EXCEPTION', exc_type, exc_val, exc_tb)
        msg = f'{exc_type.__name__}: {exc_val}' if exc_type else str(exc_val)
        try:
            if self.r.winfo_exists():
                self.status(f'Đã bắt lỗi an toàn: {msg[:96]}')
        except Exception:
            pass
        try:
            if hasattr(self, 'bell') and self.bell is not None:
                self.bell.post('Lỗi', 'Lỗi giao diện đã được ghi nhận', msg[:160])
        except Exception:
            pass
    r.report_callback_exception = _safe_tk_exception
    self.grid_on=False;self.region=None;self.assets={};self.pick=None;self.jobs=[];self.processing=False
    self.actions=['Tách phụ đề','Dịch','Kiểm duyệt','Lồng tiếng','Sửa lỗi']
    self.fields={k:value('') for k in ('S1','S2')}
    self.railbuttons={};self.reply='Xin chào! Tôi là trợ lý AI của TunVN.\nChọn clip để chỉnh sửa hoặc nhập lệnh bên dưới. Tôi có thể mở công cụ dịch, kiểm duyệt, lồng tiếng và chỉnh phụ đề.'
    self._user_sash=False
    self.project_name='Untitled Project'
    self.canvas_cfg={'ratio':'16:9','w':1920,'h':1080,'fps':30,'mode':'Fit'}
    self.view_mode='fit'
    self.view_zoom=1.0
    self.view_pan=[0.0,0.0]
    self.OX=0.0;self.OY=0.0;self.W=0;self.H=0
    self._last_frame=None
    self._blur_before_only=False
    self._blur_split_compare=False
    self.blur_panel=None
    self._pan_drag=None
    self._aspect_btns={}
    self.recent_sessions=[]
    self.tts_view=None
    self.media_mgr=media_library.MediaManager(self)
    self.media_panel=None
    self.perf_cfg=playback_engine.load_perf_cfg()
    self.hw_mgr=hardware_manager.HardwareManager(async_probe=True)
    self.hw_accel=playback_engine.HardwareAccelerator()
    self.proxy_mgr=playback_engine.ProxyManager(self)
    self.perf_stats=playback_engine.PerfStats()
    self.ai_scheduler=performance_engine.SmartAIScheduler()
    self.ai_runtime=ai_runtime_core.AIJobManager(self)
    self.ai_recovery=ai_recovery_engine.AIJobManager(self)
    self.sys_res_mgr=system_resource_manager.SystemDownloadManager(self)
    self.resource_mgr=performance_engine.SmartResourceManager(self)
    self.auto_hyst=performance_engine.AutoQualityHysteresis()
    self._draw_timer=None;self._edit_refresh_timer=None;self._cue_index_rev=-1
    self.tl_actions=timeline_context.TimelineActionEngine(self)
    self.tl_menu=timeline_context.TimelineContextMenu(self,self.tl_actions)
    self._view_img_id=None
    self._pending_frame=None
    self._pending_frame_lock=threading.Lock()
    self._frame_lru=OrderedDict()
    self._frame_lru_max=8
    self._head_line_id=None;self._head_poly_id=None
    self._scrubbing=False;self._scrub_timer=None
    self._last_ui_sync=0.0;self._last_gpu_poll=0.0
    self._cue_index={}
    task(self.hw_accel.probe)
    self._preview_saved=None
    self._media_hidden=False;self._ai_hidden=False;self._tl_hidden=False
    _emit_step(4, 0.25)
    self.header=header.HeaderBar(r,self,enable_frameless=True)
    self.header.pack(side='top',fill='x')
    self.bell=notices.Bell(self,self.header.right_zone)
    self.tm.subscribe(lambda _tm=None:self.bell.paint() if hasattr(self,'bell') and self.bell.icon.winfo_exists() else None)
    foot=box(r,'bottom',bg='footer_bg');self.state=label(foot,'Sẵn sàng  •  Nhập video để bắt đầu','status_ok')
    label(foot,'TunVN   '+header.get_app_version(),'text_muted',9,side='right')
    self.foot=foot
    # Slim 36px Realtime Audio Mixer Bar directly below Timeline & above status bar (§02)
    tk.Frame(r,bg=self.tm.get('divider'),height=1).pack(side='bottom',fill='x')
    self.audio_mixer_engine=realtime_audio_mixer.RealtimeAudioMixerEngine()
    self.playback_ctrl=playback_controller.PlaybackController(self)
    self.playback_ctrl.clock.set_audio_clock(self.audio_mixer_engine.get_playback_ms)
    self.tl_vp=timeline.TimelineViewportController(header_width=120.0,pad_right=10.0)
    self._auto_follow_playhead=False
    self._tl_height_mode='Thu gọn'
    self._active_sub_hl_id=None
    self._play_hl_last_t=-1
    self.audio_mixer_bar=realtime_audio_mixer.RealtimeAudioMixerBar(r,self,self.audio_mixer_engine)
    self.audio_mixer_bar.pack(side='bottom',fill='x')
    tk.Frame(r,bg=self.tm.get('divider'),height=1).pack(side='bottom',fill='x')
    # Persistent Stacked Workspace Container (Editor + lazy TTS) — zero pack_forget flicker!
    self.workspace_stack=tk.Frame(r,bg=self.tm.get('app_bg'),bd=0,highlightthickness=0)
    self.workspace_stack._bg_role='app_bg'
    self.tm.register(self.workspace_stack,bg='app_bg')
    self.workspace_stack.pack(fill='both',expand=True)
    outer=tk.PanedWindow(self.workspace_stack,bg=self.tm.get('divider'),bd=0,sashwidth=4)
    outer.place(relx=0,rely=0,relwidth=1,relheight=1)
    self.tm.register(outer,bg='divider')
    left=tk.PanedWindow(outer,orient='vertical',bg=self.tm.get('divider'),bd=0,sashwidth=4)
    self.tm.register(left,bg='divider')
    self.right=tk.Frame(outer,bg=self.tm.get('main_panel_bg'),highlightthickness=1,highlightbackground=self.tm.get('panel_border'))
    self.right._bg_role='main_panel_bg'
    self.tm.register(self.right,bg='main_panel_bg',highlightbackground='panel_border')
    outer.add(left,minsize=800,stretch='always');outer.add(self.right,width=self.tm.layout.get('right_w',342),minsize=262,stretch='never')
    self.outer=outer;self.left=left
    outer.bind('<ButtonRelease-1>',lambda e:self._capture_layout(),add='+')
    left.bind('<ButtonRelease-1>',lambda e:self._capture_layout(),add='+')
    self.composer=box(self.right,'bottom',bg='secondary_panel_bg')
    self.prompt=tk.Text(self.composer,height=3,wrap='word',relief='flat',bd=0,font=('Segoe UI',-12),bg=self.tm.get('input_bg'),fg=self.tm.get('text_primary'),insertbackground=self.tm.get('text_primary'),highlightthickness=1,highlightbackground=self.tm.get('input_border'),highlightcolor=self.tm.get('focus_border'),padx=7,pady=7)
    self.tm.register(self.prompt,bg='input_bg',fg='text_primary',insertbackground='text_primary',highlightbackground='input_border',highlightcolor='focus_border')
    label(box(self.composer,bg='secondary_panel_bg'),'Nhập lệnh hoặc hỏi AI','text_muted',9)
    self.prompt.pack(fill='x',padx=6,pady=5)
    self.prompt.bind('<Return>',lambda e:(self.send(), 'break')[1])
    actions=box(self.composer,bg='secondary_panel_bg')
    btn(actions,'Tệp',self.importer);btn(actions,'Mẫu lệnh',self.templates);btn(actions,'Gửi  ›',self.send,True,'right')
    self.tabs=box(self.right,bg='secondary_panel_bg')
    wrap=box(self.right,fill='both',expand=True,bg='main_panel_bg')
    rc=tk.Canvas(wrap,bg=self.tm.get('main_panel_bg'),highlightthickness=0,width=255)
    self.tm.register(rc,bg='main_panel_bg')
    sb=ttk.Scrollbar(wrap,command=rc.yview);sb.pack(side='right',fill='y');rc.pack(fill='both',expand=True)
    rc.configure(yscrollcommand=sb.set);self.prop=tk.Frame(rc,bg=self.tm.get('main_panel_bg'),padx=6)
    self.prop._bg_role='main_panel_bg'
    self.tm.register(self.prop,bg='main_panel_bg')
    win=rc.create_window(0,0,window=self.prop,anchor='nw')
    rc.bind('<Configure>',lambda e:rc.itemconfig(win,width=e.width))
    self.prop.bind('<Configure>',lambda e:rc.configure(scrollregion=rc.bbox('all')))
    self.rc=rc
    def wheel(e):
        if str(e.widget).startswith(str(rc)) and e.widget.winfo_class() not in ('TCombobox','Spinbox','Text'):
            rc.yview_scroll(3 if getattr(e,'num',0)==5 or e.delta<0 else -3,'units')
    for ev in ('<MouseWheel>','<Button-4>','<Button-5>'):r.bind(ev,wheel,add='+')
    upper=tk.Frame(left,bg=self.tm.get('app_bg'));upper._bg_role='app_bg';self.tm.register(upper,bg='app_bg')
    lower=tk.Frame(left,bg=self.tm.get('timeline_bg'));lower._bg_role='timeline_bg';self.tm.register(lower,bg='timeline_bg')
    self.upper=upper;self.lower=lower
    left.add(upper,minsize=300,stretch='always');left.add(lower,height=min(220,self.tm.layout.get('timeline_h',138)),minsize=96,stretch='never')
    rail=box(upper,'left','y',bg='sidebar_bg')
    rail_items=[
        ('Media','media'),('Phụ đề','sub'),('LUT','lut'),
        ('Sticker','sticker'),('Blur','blur'),('Hàng đợi','queue'),
        ('OCR','ocr'),('Xóa sub','remove_sub'),('Tách âm','audio'),('Công cụ','tools'),
    ]
    for title,glyph in rail_items:
        w=tk.Button(rail,text=title,compound='top',command=lambda n=title:self.panel(n),font=('Segoe UI',-10),fg=self.tm.get('text_secondary'),bg=self.tm.get('sidebar_bg'),bd=0,highlightthickness=0,width=64,pady=3,activebackground=self.tm.get('hover_bg'),activeforeground=self.tm.get('text_primary'),cursor='hand2')
        self.tm.register(w,bg='sidebar_bg',fg='text_secondary',activebackground='hover_bg',activeforeground='text_primary')
        self.icon_mgr.bind(w,'rail_'+glyph,size='sidebar',circular=True,state_fn=lambda n=title:('active' if getattr(self,'page',None)==n else 'normal'),hover=True)
        w.glyph=glyph;w.pack(fill='x',pady=1,expand=True);self.railbuttons[title]=w
    def fitrail(e):
        n=max(1,len(self.railbuttons))
        show_lbl=self.icon_mgr.cfg.get('show_labels',True) and e.height>=420
        avail=max(20,(e.height-8)//n-(18 if show_lbl else 6))
        sz=min(self.icon_mgr.cfg.get('sidebar_size',32),avail)
        fit_key=(sz,show_lbl,avail>=28)
        if fit_key==self._last_rail_fit:return
        self._last_rail_fit=fit_key
        for name,w in self.railbuttons.items():
            st='active' if getattr(self,'page',None)==name else 'normal'
            ph=self.icon_mgr.get('rail_'+w.glyph,size=sz,state=st,circular=True)
            w._icon_state_key=('rail_'+w.glyph,sz,st,True,self.tm.name)
            w._icon_ref=ph
            w.configure(image=ph,pady=1 if avail>=28 else 0,compound='top',text=name if show_lbl else '')
    rail.bind('<Configure>',fitrail)
    for name,w in self.railbuttons.items():icons.hint(w,name)
    self.work=tk.PanedWindow(upper,orient='horizontal',bg=self.tm.get('divider'),bd=0,sashwidth=4)
    self.tm.register(self.work,bg='divider')
    self.work.pack(side='right',fill='both',expand=True)
    self.lib=tk.Frame(self.work,bg=self.tm.get('main_panel_bg'),highlightthickness=1,highlightbackground=self.tm.get('panel_border'))
    self.lib._bg_role='main_panel_bg'
    self.center=tk.Frame(self.work,bg=self.tm.get('main_panel_bg'),highlightthickness=1,highlightbackground=self.tm.get('panel_border'))
    self.center._bg_role='main_panel_bg'
    self.tm.register(self.lib,bg='main_panel_bg',highlightbackground='panel_border')
    self.tm.register(self.center,bg='main_panel_bg',highlightbackground='panel_border')
    self.work.add(self.lib,width=self.tm.layout.get('left_w',310),minsize=265,stretch='never')
    self.work.add(self.center,minsize=420,stretch='always')
    self.work.bind('<ButtonRelease-1>',lambda e:self._capture_layout(),add='+')
    self.r.bind('<Configure>',self.sizing,add='+')
    tools=box(self.center,bg='toolbar_bg')
    label(tools,'Player','text_primary',10,True)
    self.details=label(tools,'','text_muted',8)
    for title,fn in [('Ảnh bìa',self.photo),('OCR',lambda:self.dialog('Tách phụ đề',True)),('Vẽ blur',self.draw_blur),('Lưới căn',self.grid_toggle)]:
        btn(tools,title,fn,False,'right').configure(font=('Segoe UI',-11))
    self._btn_view_orig=tk.Button(tools,text='👁 Xem gốc',bg=self.tm.get('input_bg'),fg=self.tm.get('text_primary'),activebackground=self.tm.get('accent'),activeforeground=self.tm.get('active_button_text'),bd=0,padx=8,pady=3,cursor='hand2',font=('Segoe UI Semibold',-10))
    self._btn_view_orig.pack(side='right',padx=(0,4))
    self.tm.register(self._btn_view_orig,bg='input_bg',fg='text_primary',activebackground='accent',activeforeground='active_button_text')
    self._btn_view_orig.bind('<ButtonPress-1>',lambda _e:self.set_blur_before_only(True))
    self._btn_view_orig.bind('<ButtonRelease-1>',lambda _e:self.set_blur_before_only(False))
    self.perf_btn=btn(tools,'⚡ Hiệu suất',lambda:playback_engine.open_performance_dialog(self),False,'right')
    self.perf_btn.configure(font=('Segoe UI',-10))
    self.perf_btn.bind('<Button-3>',lambda _e:performance_engine.open_performance_monitor(self))
    icons.hint(self.perf_btn,'Cài đặt Hiệu suất, GPU Decode, Proxy & HUD (Chuột phải: Mở Monitor)')
    self.preview_qual_var=tk.StringVar(value=self.perf_cfg.get('preview_quality','Auto'))
    self.preview_qual_cb=ttk.Combobox(tools,textvariable=self.preview_qual_var,values=list(playback_engine.PREVIEW_QUALITIES),state='readonly',width=5)
    self.preview_qual_cb.pack(side='right',padx=(2,4),pady=4)
    self.preview_qual_var.trace_add('write',self._on_preview_quality_change)
    icons.hint(self.preview_qual_cb,'Chất lượng xem trước (Auto / Full / 1/2 / 1/4 / 1/8)')
    self._aspect_seg=tk.Frame(tools,bg=self.tm.get('input_bg'),highlightthickness=1,highlightbackground=self.tm.get('border_secondary'))
    self.tm.register(self._aspect_seg,bg='input_bg',highlightbackground='border_secondary')
    self._aspect_seg.pack(side='right',padx=(4,4),pady=3)
    for asp,lbl,tip in [('9:16','▯ 9:16','Khung hình dọc (9:16 · 1080×1920)'),('16:9','▭ 16:9','Khung hình ngang (16:9 · 1920×1080)')]:
        b=tk.Button(self._aspect_seg,text=lbl,command=lambda a=asp:self.set_canvas_aspect(a),bd=0,relief='flat',highlightthickness=0,padx=7,pady=2,cursor='hand2',font=('Segoe UI Semibold',-10))
        b.pack(side='left')
        icons.hint(b,tip)
        self._aspect_btns[asp]=b
    self._refresh_aspect_buttons()
    self.preview_banner=tk.Frame(self.center,bg=self.tm.get('accent_bg'),padx=8,pady=4)
    self.tm.register(self.preview_banner,bg='accent_bg')
    self.preview_banner_lbl=tk.Label(self.preview_banner,text='',bg=self.tm.get('accent_bg'),fg=self.tm.get('accent'),font=('Segoe UI Semibold',-11))
    self.tm.register(self.preview_banner_lbl,bg='accent_bg',fg='accent')
    self.preview_banner_lbl.pack(side='left')
    self.preview_back_btn=tk.Button(self.preview_banner,text='← Quay lại Timeline',command=self.exit_source_preview,bg=self.tm.get('accent'),fg=self.tm.get('active_button_text'),bd=0,relief='flat',padx=9,pady=2,cursor='hand2',font=('Segoe UI Semibold',-10))
    self.tm.register(self.preview_back_btn,bg='accent',fg='active_button_text')
    self.preview_back_btn.pack(side='right')
    self.panel('Media')
    trans=box(self.center,'bottom',bg='toolbar_bg')
    trans.configure(height=56);trans.pack_propagate(False)
    self.time=label(trans,'00:00 / 00:00','accent',9,True)
    self.view_mode_var=tk.StringVar(value='Vừa khung')
    self.view_mode_cb=ttk.Combobox(trans,textvariable=self.view_mode_var,values=['Vừa khung','Lấp đầy','Nền Blur','100%','Tùy chỉnh'],state='readonly',width=11)
    self.view_mode_cb.pack(side='left',padx=(6,2),pady=4)
    self.view_mode_var.trace_add('write',self._on_view_mode_change)
    icons.hint(self.view_mode_cb,'Chế độ hiển thị khung hình & tỷ lệ xem trước')
    self.view_zoom_btn=tk.Button(trans,text='Fit',command=self.reset_view_zoom,bg=self.tm.get('input_bg'),fg=self.tm.get('text_secondary'),activebackground=self.tm.get('hover_bg'),activeforeground=self.tm.get('text_primary'),bd=0,relief='flat',padx=6,pady=2,cursor='hand2',font=('Segoe UI',-10))
    self.tm.register(self.view_zoom_btn,bg='input_bg',fg='text_secondary',activebackground='hover_bg',activeforeground='text_primary')
    self.view_zoom_btn.pack(side='left',padx=(2,4),pady=4)
    icons.hint(self.view_zoom_btn,'Nhấn để đặt lại về Vừa khung · Cuộn chuột trên Player để Zoom 25%–300%')
    controls=tk.Frame(trans,bg=self.tm.get('toolbar_bg'));controls._bg_role='toolbar_bg';self.tm.register(controls,bg='toolbar_bg')
    controls.place(relx=.5,rely=.5,anchor='center')
    btn(controls,'|‹',lambda:self.playback_ctrl.seek(0))
    btn(controls,'‹',lambda:self.playback_ctrl.step_frames(-1))
    # Circular Smart Play (38px core / 46px live progress ring, #50E3BE, 120ms hover, 80ms press, 140ms morph, 1.8s glow, 60 FPS)
    self.playbtn=smart_play_widget.CircularSmartPlayButton(controls,self,self.playback_ctrl.toggle_play_pause)
    icons.hint(self.playbtn,'Circular Smart Play · Phát hoặc tạm dừng (Space / K)')
    self.playbtn.pack(side='left',padx=5)
    self.eq_widget=smart_play_widget.FiveBarEqualizer(controls,self)
    icons.hint(self.eq_widget,'Equalizer 5 thanh (30 Hz · PCM thực tế)')
    self.eq_widget.pack(side='left',padx=(0,4))
    self.playback_ctrl.add_listener(self._on_playback_state_changed)
    self.tm.subscribe(lambda _tm=None:self._render_play_button())
    self._render_play_button()
    btn(controls,'›',lambda:self.playback_ctrl.step_frames(1))
    btn(controls,'›|',lambda:self.playback_ctrl.seek(max(0,self.m['dur']-100)))
    btn(trans,'Toàn màn hình',self.fullscreen,False,'right').configure(font=('Segoe UI',-10))
    def _on_escape(e):
        if e.widget.winfo_class() in ('Entry','TEntry','Text','TCombobox','Spinbox'):return
        if getattr(self,'boxdrag',None):
            c_drag,_x0,_y0,s0=self.boxdrag[:4]
            if c_drag and c_drag.get('k') in TEXT:c_drag['style'].update(s0)
            elif c_drag:c_drag.update(s0)
            self.boxdrag=None
            self._draw_overlays()
            self.status('Đã hủy thao tác kéo')
            return 'break'
        if r.attributes('-fullscreen'):
            r.attributes('-fullscreen',False);return 'break'
        if self.ids or self.sel:
            self.clear_selection();return 'break'
    r.bind('<Escape>',_on_escape)
    self.view=tk.Canvas(self.center,bg=self.tm.get('preview_bg'),highlightthickness=0,width=50,height=30);self.view.pack(fill='both',expand=True)
    self.view._tunvn_scroll_owner='player'
    self.tm.register(self.view,bg='preview_bg')
    self.view.bind('<Configure>',self._on_view_configure);self.view.bind('<Button-1>',self.canvas_down);self.view.bind('<B1-Motion>',self.canvas_move);self.view.bind('<Double-Button-1>',self._open_inline_preview_text_edit)
    self.view.bind('<Motion>',self._on_view_hover)
    self.view.bind('<MouseWheel>',self._on_view_wheel)
    self.view.bind('<Button-2>',self._on_pan_start);self.view.bind('<B2-Motion>',self._on_pan_move);self.view.bind('<ButtonRelease-2>',self._on_pan_end)
    self.view.bind('<Double-Button-1>',lambda e:self.reset_view_zoom() if self.view_mode!='fit' else None)
    for _ak,_dx,_dy in [('<Left>',-1,0),('<Right>',1,0),('<Up>',0,-1),('<Down>',0,1),
                        ('<Shift-Left>',-10,0),('<Shift-Right>',10,0),('<Shift-Up>',0,-10),('<Shift-Down>',0,10)]:
        self.view.bind(_ak,lambda e,dx=_dx,dy=_dy:self._nudge_selected_text(dx,dy))
    self.compact=True
    self.view.bind('<ButtonRelease-1>',self.drop_box)
    _emit_step(5, 0.25)
    # TunVN Compact Timeline Pro — Single-row 32px Toolbar (Left: Edit | Right: Snap, Link, Fit, Zoom)
    bar=tk.Frame(lower,bg=self.tm.get('timeline_toolbar'),height=32)
    bar._bg_role='timeline_toolbar';self.tm.register(bar,bg='timeline_toolbar')
    bar.pack(side='top',fill='x')
    bar.pack_propagate(False)
    def tool(s,fn,side='left'):
        w=btn(bar,s,fn,False,side);w.configure(font=('Segoe UI',-10),pady=2,padx=5)
        return w
    # LEFT: Undo, Redo, Split, Duplicate, Delete, Mute, +T, +A
    for title,fn in [('↶',lambda:self.history(False)),('↷',lambda:self.history(True)),('Tách',self.split),('Nhân bản',self.duplicate),('Xóa',self.delete),('🔇',self.mute),('+T',lambda:self.add('T1')),('+A',lambda:self.add('A1'))]:
        tool(title,fn)
    self.selection=label(bar,'','text_muted',9)

    # RIGHT (§07, §10): [5 giờ] [Vừa khung] [Đến đầu phát] [Theo phát] [−] ━━●━━ [+] [100%]
    self.zoom_pct_lbl=tk.Label(bar,text='100%',width=6,anchor='e',bg=self.tm.get('timeline_toolbar'),fg=self.tm.get('text_secondary'),font=('Consolas',-10))
    self.tm.register(self.zoom_pct_lbl,bg='timeline_toolbar',fg='text_secondary')
    self.zoom_pct_lbl.pack(side='right',padx=(2,6))
    tool('+',lambda:self.scale(1.25),side='right').configure(padx=3)
    self.zoomvar=tk.DoubleVar(value=50.0)
    self.zoom_scale=tk.Scale(bar,from_=0,to=100,variable=self.zoomvar,command=self.zoom_slide,orient='horizontal',showvalue=False,highlightthickness=0,bd=0,bg=self.tm.get('accent'),activebackground=self.tm.get('accent_hover'),troughcolor=self.tm.get('input_bg'),width=6,sliderlength=11,length=96)
    self.tm.register(self.zoom_scale,bg='accent',activebackground='accent_hover',troughcolor='input_bg')
    self.zoom_scale.pack(side='right',padx=2)
    tool('−',lambda:self.scale(1/1.25),side='right').configure(padx=3)
    self.followbtn=tool('Theo phát',self.toggle_auto_follow,side='right');self.tm.rebind(self.followbtn,fg='text_muted')
    tool('Đến đầu phát',self.center_head,side='right').configure(padx=5)
    tool('Vừa khung',lambda:self.scale(0),side='right').configure(padx=5)
    tool('5 giờ',self.fit_5_hours,side='right').configure(padx=5)
    self.linkbtn=tool('Liên kết',lambda:self.switch('link'),side='right')
    self.snapbtn=tool('Hít',lambda:self.switch('snap'),side='right');self.tm.rebind(self.snapbtn,fg='accent')
    self.more=self.linkbtn
    self.ripplebtn=self.snapbtn
    self.wavebtn=self.snapbtn
    self._v1_mode_btns={}
    self._tl_mode_btns={}
    self.collapsebtn=self.snapbtn

    # Virtual Timeline Canvas + Fixed Vertical Scrollbar + 8px Independent Horizontal Scrollbar (§06)
    tl_body=tk.Frame(lower,bg=self.tm.get('timeline_bg'))
    self.tm.register(tl_body,bg='timeline_bg')
    tl_body.pack(fill='both',expand=True)
    self.tl=tk.Canvas(tl_body,bg=self.tm.get('timeline_bg'),bd=0,highlightthickness=0,width=100,height=120)
    self.tl._tunvn_scroll_owner='timeline'
    self.tm.register(self.tl,bg='timeline_bg')
    self.tl_hdr=tk.Canvas(tl_body,bg=self.tm.get('timeline_bg'),bd=0,highlightthickness=0,width=120)
    self.tl_hdr._tunvn_scroll_owner='timeline'
    self.tm.register(self.tl_hdr,bg='timeline_bg')
    self.tl_hscroll=timeline.TimelineScrollBar(tl_body,self.tm,self._on_tl_hscroll)
    self.tl_hscroll.pack(side='bottom',fill='x')
    def _sync_yview(*args):
        self.tl.yview(*args)
        self.tl_hdr.yview(*args)
    v_sc=ttk.Scrollbar(tl_body,orient='vertical',command=_sync_yview)
    v_sc.pack(side='right',fill='y')
    self.vertical=v_sc
    def _on_tl_yscroll(lo,hi):
        v_sc.set(lo,hi)
        try:self.tl_hdr.yview_moveto(lo)
        except Exception:pass
    self.tl.configure(yscrollcommand=_on_tl_yscroll)
    self.tl.pack(fill='both',expand=True)
    self.tl_hdr.place(x=0,y=0,width=120,relheight=1.0)
    self.tl_hdr.bind('<Button-1>',self.down)
    self.tl_hdr.bind('<Button-3>',self._tl_hdr_right_click)
    self.tl_hdr.bind('<Double-Button-1>',self._tl_hdr_double_click)
    self.tl_hdr.bind('<B1-Motion>',self.move)
    self.tl_hdr.bind('<ButtonRelease-1>',self.release)
    self.tl_hdr.bind('<Motion>',self._tl_hover)
    self.tl_hdr.bind('<Control-MouseWheel>',self._tl_hdr_ctrl_wheel)
    self.tl_hdr.bind('<MouseWheel>',lambda e:(_sync_yview('scroll',-1 if e.delta>0 else 1,'units'),'break')[1])
    self.tl.bind('<MouseWheel>',lambda e:(_sync_yview('scroll',-1 if e.delta>0 else 1,'units'),'break')[1])
    def _on_tl_configure(e):
        sz=(e.width,e.height)
        if sz==self._last_tl_size:return
        self._last_tl_size=sz
        self.schedule_draw()
    for event,fn in [
        ('<Configure>',_on_tl_configure),('<Button-1>',self.down),('<B1-Motion>',self.move),
        ('<ButtonRelease-1>',self.release),('<Motion>',self._tl_hover),('<Button-3>',self.timeline_context_click),
        ('<Control-MouseWheel>',self._tl_ctrl_wheel),('<Alt-MouseWheel>',self._tl_alt_wheel),
        ('<Shift-MouseWheel>',self._tl_shift_wheel),('<Double-Button-1>',self._tl_double_click),
    ]:
        self.tl.bind(event,fn)
    def _global_key(e,fn,kname):
        foc=r.focus_get()
        if e.widget.winfo_class() in ('Entry','TEntry','Text','TCombobox','Spinbox','TSpinbox'):return
        if foc is not None and foc.winfo_class() in ('Entry','TEntry','Text','TCombobox','Spinbox','TSpinbox'):return
        if self.media_panel and str(e.widget).startswith(str(self.media_panel)) and kname in ('Delete','Control-z','Control-y'):return
        fn()
        return 'break'
    self._space_held=False
    def _on_space_press(e):
        foc=r.focus_get()
        if e.widget.winfo_class() in ('Entry','TEntry','Text','TCombobox','Spinbox','TSpinbox'):return
        if foc is not None and foc.winfo_class() in ('Entry','TEntry','Text','TCombobox','Spinbox','TSpinbox'):return
        if self._space_held:return 'break'
        self._space_held=True
        self.toggle()
        return 'break'
    def _on_space_release(_e):
        self._space_held=False
    r.bind('<KeyPress-space>',_on_space_press)
    r.bind('<KeyRelease-space>',_on_space_release)
    for key,fn in [
        ('k',lambda:self.playback_ctrl.pause() if self.playback_ctrl.is_playing else self.toggle()),
        ('K',lambda:self.playback_ctrl.pause() if self.playback_ctrl.is_playing else self.toggle()),
        ('j',lambda:self.playback_ctrl.shuttle_back()),('J',lambda:self.playback_ctrl.shuttle_back()),
        ('l',lambda:self.playback_ctrl.shuttle_forward()),('L',lambda:self.playback_ctrl.shuttle_forward()),
        ('m',lambda:self.playback_ctrl.toggle_mute_preview()),('M',lambda:self.playback_ctrl.toggle_mute_preview()),
        ('f',lambda:self.scale(0)),('F',self.fit_5_hours),
        ('c',self.center_head),('C',self.center_head),
        ('plus',lambda:self.scale(1.25)),('equal',lambda:self.scale(1.25)),('minus',lambda:self.scale(1/1.25)),
        ('Delete',self.delete),('Control-z',lambda:self.history(False)),
        ('Control-y',lambda:self.history(True)),('Control-b',self.split),('Control-d',self.duplicate),
        ('Control-c',lambda:self.tl_actions.copy_selected()),('Control-v',lambda:self.tl_actions.paste_at_playhead()),
        ('Control-a',lambda:self.tl_actions.select_all_timeline()),
        ('Control-n',self.new_session),
        ('Control-s',self.save),('Control-o',self.load),('Control-e',self.export),('Control-i',self.importer),
        ('Left',lambda:self.playback_ctrl.step_frames(-1)),
        ('Right',lambda:self.playback_ctrl.step_frames(1)),
        ('Shift-Left',lambda:self.playback_ctrl.seek(self.at-1000)),
        ('Shift-Right',lambda:self.playback_ctrl.seek(self.at+1000)),
        ('Home',lambda:self.playback_ctrl.seek(0)),
        ('End',lambda:self.playback_ctrl.seek(max(0,self.m['dur']-100))),
    ]:
        r.bind('<'+key+'>',lambda e,fn=fn,kn=key:_global_key(e,fn,kn))
    _emit_step(6, 0.35)
    self.inspector('AI Edit');self.pump();r.protocol('WM_DELETE_WINDOW',self.close)
    _emit_step(6, 0.95)

 def _current_canvas_dims(self):
    if self.m.get('file'):
        return C.canvas_dims(self.m)
    return int(self.canvas_cfg.get('w',1920)),int(self.canvas_cfg.get('h',1080))

 def _refresh_aspect_buttons(self):
    active=self.m.get('canvas_aspect') if self.m.get('file') else self.canvas_cfg.get('ratio','16:9')
    if active not in ('9:16','16:9'):
        cw,ch=self._current_canvas_dims()
        active='9:16' if ch>cw else '16:9'
    for asp,b in getattr(self,'_aspect_btns',{}).items():
        if asp==active:
            self.tm.rebind(b,bg='accent',fg='active_button_text',activebackground='accent_hover',activeforeground='active_button_text')
        else:
            self.tm.rebind(b,bg='input_bg',fg='text_secondary',activebackground='hover_bg',activeforeground='text_primary')

 def set_canvas_aspect(self,aspect):
    if aspect not in C.CANVAS_PRESETS:return
    cw,ch=C.CANVAS_PRESETS[aspect]
    self.canvas_cfg.update(ratio=aspect,w=cw,h=ch)
    was_playing=self.playing
    if self.m.get('file'):
        C.set_canvas_aspect(self.m,aspect)
        self._last_frame=None
    self._blur_before_only=False
    self._blur_split_compare=False
    self.blur_panel=None
    self.view_mode='fit';self.view_zoom=1.0;self.view_pan=[0.0,0.0]
    self._sync_view_mode_ui()
    self._refresh_aspect_buttons()
    fps=self.m.get('fps') or self.canvas_cfg.get('fps',30)
    self.header.update_project_info(self.project_name,cw,ch,fps)
    self.status(f'Khung hình {aspect}  •  {cw} × {ch}')
    self.refresh(was_playing)

 def _sync_view_mode_ui(self):
    if not hasattr(self,'view_zoom_btn'):return
    if self.view_mode=='100%':
        self.view_zoom_btn.config(text='100%')
    elif self.view_mode=='custom':
        self.view_zoom_btn.config(text=f'{round(self.view_zoom*100)}%')
    else:
        fit=self.m.get('canvas_fit','fit')
        self.view_zoom_btn.config(text='Fill' if fit=='fill' else ('Blur' if fit=='blur_bg' else 'Fit'))

 def reset_view_zoom(self):
    self.view_mode='fit';self.view_zoom=1.0;self.view_pan=[0.0,0.0]
    fit=self.m.get('canvas_fit','fit')
    lbl='Lấp đầy' if fit=='fill' else ('Nền Blur' if fit=='blur_bg' else 'Vừa khung')
    self._syncing_vm=True
    try:self.view_mode_var.set(lbl)
    finally:self._syncing_vm=False
    self._sync_view_mode_ui()
    if self._last_frame and not self.playing:
        self._repaint_cached_frame()
    else:
        self.refresh(self.playing)

 def _on_view_mode_change(self,*_):
    if getattr(self,'_syncing_vm',False):return
    val=self.view_mode_var.get()
    was_playing=self.playing
    need_redecode=False
    if val=='Vừa khung':
        if self.m.get('canvas_fit','fit')!='fit':
            self.m['canvas_fit']='fit';self.canvas_cfg['mode']='Fit';self._last_frame=None;need_redecode=True
        self.view_mode='fit';self.view_zoom=1.0;self.view_pan=[0.0,0.0]
    elif val=='Lấp đầy':
        if self.m.get('canvas_fit','fit')!='fill':
            self.m['canvas_fit']='fill';self.canvas_cfg['mode']='Fill';self._last_frame=None;need_redecode=True
        self.view_mode='fit';self.view_zoom=1.0;self.view_pan=[0.0,0.0]
    elif val=='Nền Blur':
        if self.m.get('canvas_fit','fit')!='blur_bg':
            self.m['canvas_fit']='blur_bg';self.canvas_cfg['mode']='Blur Background';self._last_frame=None;need_redecode=True
        self.view_mode='fit';self.view_zoom=1.0;self.view_pan=[0.0,0.0]
    elif val=='100%':
        self.view_mode='100%';self.view_zoom=1.0;self.view_pan=[0.0,0.0]
    elif val=='Tùy chỉnh':
        self.view_mode='custom'
        if abs(self.view_zoom-1.0)<0.01:self.view_zoom=1.25
    self._sync_view_mode_ui()
    if not need_redecode and self._last_frame and not was_playing:
        self._repaint_cached_frame()
    else:
        self.refresh(was_playing)

 def _on_view_wheel(self,e):
    if not self.m.get('file'):return
    factor=1.12 if e.delta>0 else 1/1.12
    if self.view_mode!='custom':
        self.view_mode='custom';self.view_zoom=1.0
        self._syncing_vm=True
        try:self.view_mode_var.set('Tùy chỉnh')
        finally:self._syncing_vm=False
    self.view_zoom=max(0.25,min(3.0,self.view_zoom*factor))
    self._sync_view_mode_ui()
    if self._last_frame and not self.playing:
        self._repaint_cached_frame()

 def _on_pan_start(self,e):
    if self.view_mode in ('100%','custom'):
        self._pan_drag=(e.x,e.y,self.view_pan[0],self.view_pan[1])

 def _on_pan_move(self,e):
    if not self._pan_drag:return
    sx,sy,px,py=self._pan_drag
    self.view_pan=[px+(e.x-sx),py+(e.y-sy)]
    if self._last_frame and not self.playing:
        self._repaint_cached_frame()

 def _on_pan_end(self,_e):
    self._pan_drag=None

 def _on_view_configure(self,e):
    # Guard against minimized/0x0 window geometry (§05)
    if getattr(self,'_closing',False) or e.width<32 or e.height<32:
        return
    try:
        if self.r.state()=='iconic':return
    except Exception:
        pass
    sz=(e.width,e.height)
    if sz==self._last_view_size:return
    prev=self._last_view_size
    self._last_view_size=sz
    if not self.m.get('file'):
        self.refresh();return
    if self._last_frame and not self.playing:
        self._repaint_cached_frame()
        return
    # Never interrupt/restart active video playback on window drag or resize jitter!
    if self.playing and prev is not None and abs(sz[0]-prev[0])<160 and abs(sz[1]-prev[1])<160:
        return
    if getattr(self,'_view_cfg_timer',None):
        try:self.r.after_cancel(self._view_cfg_timer)
        except Exception:pass
    def _do_cfg_refresh():
        self._view_cfg_timer=None
        if getattr(self,'_closing',False):return
        try:
            if not self.r.winfo_exists() or self.r.state()=='iconic':return
        except Exception:return
        self.refresh(self.playing)
    self._view_cfg_timer=self.r.after(180,_do_cfg_refresh)

 def _repaint_cached_frame(self):
    if not self._last_frame:return
    data,dw,dh,t=self._last_frame
    self.paint(data,dw,dh,t,0.0,0.0)

 def _on_preview_quality_change(self,*_):
    q=self.preview_qual_var.get()
    if q!=self.perf_cfg.get('preview_quality'):
        self.perf_cfg['preview_quality']=q
        playback_engine.save_perf_cfg(self.perf_cfg)
        self.status('Chất lượng Preview  •  '+q)
        if self.m.get('file'):self.refresh(self.playing)

 def apply_perf_cfg(self,new_cfg):
    self.perf_cfg.update(new_cfg)
    self.perf_cfg['show_hud']=bool(self.perf_cfg.get('show_player_hud',False))
    playback_engine.save_perf_cfg(self.perf_cfg)
    if not self.perf_cfg['show_hud'] and hasattr(self,'view') and self.view.winfo_exists():
        self.view.delete('perf_hud')
    if self.preview_qual_var.get()!=self.perf_cfg.get('preview_quality','Auto'):
        self.preview_qual_var.set(self.perf_cfg.get('preview_quality','Auto'))
    if self.perf_cfg.get('auto_proxy') and self.m.get('file') and max(self.m.get('w',0),self.m.get('h',0))>=1920:
        self.proxy_mgr.build_proxy(self.m['file'],self.perf_cfg.get('proxy_res','720p'))
    self.status('Đã lưu cấu hình Hiệu suất  •  '+self.perf_cfg.get('mode','Tự động'))
    if self.m.get('file'):self.refresh(self.playing)

 def _rebuild_cue_index(self):
    cur_rev=(self.tl_actions.revision if hasattr(self,'tl_actions') else 0,len(self.m.get('clips',[])))
    if getattr(self,'_cue_index_rev',None)==cur_rev and self._cue_index:return
    self._cue_index_rev=cur_rev
    idx={}
    for k in ('S1','S2','T1'):
        rows=sorted([c for c in self.m.get('clips',[]) if c['k']==k],key=lambda x:x['a'])
        idx[k]=([c['a'] for c in rows],rows)
    self._cue_index=idx

 def schedule_draw(self):
    if getattr(self,'_draw_timer',None):return
    self._draw_timer=self.r.after(16,self._flush_draw)

 def _flush_draw(self):
    self._draw_timer=None
    self.draw()

 def schedule_refresh(self,delay_ms=70):
    if getattr(self,'_edit_refresh_timer',None):
        self.r.after_cancel(self._edit_refresh_timer)
    self._edit_refresh_timer=self.r.after(delay_ms,lambda:(setattr(self,'_edit_refresh_timer',None),self.refresh(False)))

 def _active_cue(self,k,t):
    pair=self._cue_index.get(k)
    if not pair:return None
    starts,rows=pair
    pos=bisect_right(starts,t)-1
    if 0<=pos<len(rows) and rows[pos]['a']<=t<rows[pos]['b']:
        return rows[pos]
    return None

 def preview_source_media(self,item):
    """Temporarily preview a Media Library item in Player without erasing Timeline or Playhead."""
    if item['kind'] not in ('Video','Image'):
        return self.status(f"{item['display_name']}  •  {item['kind']}")
    if self._preview_saved is None:
        self._preview_saved=(self.m,self.at,self.sel,set(self.ids))
    self.stop()
    if item['kind']=='Video':
        tmp_m=C.new(item['path'])
    else:
        tmp_m=dict(clips=[C.clip('V2',0,5000,item['display_name'],file=item['path'],x=0,y=0,w=100)],dur=5000,hidden=[],locked=[],file=item['path'],audio='',w=item['w'] or 1280,h=item['h'] or 720,fps=25,context='')
    self.m=tmp_m;self.at=0
    self.preview_banner_lbl.config(text='Xem trước nguồn  •  '+item['display_name'])
    if not self.preview_banner.winfo_ismapped():
        self.preview_banner.pack(side='top',fill='x',before=self.view)
    self.refresh()
    self.status('Đang xem trước nguồn: '+item['display_name'])

 def exit_source_preview(self):
    if self._preview_saved is None:return
    self.stop()
    self.m,self.at,self.sel,self.ids=self._preview_saved
    self._preview_saved=None
    self.preview_banner.pack_forget()
    self.update()
    self.status('Đã quay lại Timeline')

 def switch_workspace(self,mode):
    if getattr(self,'_closing',False):return
    t0=time.perf_counter()
    crash_logger.set_last_action(f'switch_workspace:{mode}',tab=mode)
    if mode=='TTS':
        if self.tts_view is None or not self.tts_view.winfo_exists():
            self.tts_view=header.TTSWorkspace(self.workspace_stack,self)
            self.tts_view.place(relx=0,rely=0,relwidth=1,relheight=1)
        self.tts_view.tkraise()
        self.status('Không gian TTS Studio')
    else:
        if self.outer.winfo_exists():
            self.outer.tkraise()
        self.status('Chế độ Editor')
    self.ui_diag.record_op('tab:workspace_'+mode,(time.perf_counter()-t0)*1000.0)

 def reset_workspace(self,clear_media=False,show_toast=True):
    return workspace_reset.reset_workspace(self,clear_media=clear_media,show_toast=show_toast)

 def new_session(self):
    if workspace_reset.has_active_session_content(self):
        if not workspace_reset.confirm_workspace_reset(self,title='Làm mới phiên làm việc?'):
            return
    self.reset_workspace(clear_media=False,show_toast=True)

 def toggle_ai_panel(self):
    if self._ai_hidden:
        self.outer.add(self.right,width=self.tm.layout.get('right_w',342),minsize=262,stretch='never')
        self._ai_hidden=False
    self.inspector('AI Edit')
    self.prompt.focus_set()

 def apply_layout_preset(self,preset):
    if self.header.mode!='Editor':self.header.set_mode('Editor')
    ow=max(800,self.outer.winfo_width());lh=max(500,self.left.winfo_height())
    if preset in ('default','reset'):
        if self._media_hidden:self.work.add(self.lib,before=self.center,width=274,minsize=230,stretch='never');self._media_hidden=False
        if self._ai_hidden:self.outer.add(self.right,width=342,minsize=262,stretch='never');self._ai_hidden=False
        if self._tl_hidden:self.left.add(self.lower,height=256,minsize=171,stretch='never');self._tl_hidden=False
        self._user_sash=False
        self.outer.sash_place(0,max(420,ow-342),0)
        self.left.sash_place(0,0,max(240,lh-256))
        self.status('Bố cục  •  Mặc định')
    elif preset=='preview':
        if not self._media_hidden:self.work.forget(self.lib);self._media_hidden=True
        if not self._ai_hidden:self.outer.forget(self.right);self._ai_hidden=True
        self.left.sash_place(0,0,max(320,lh-180))
        self._user_sash=True;self.status('Bố cục  •  Tập trung Preview')
    elif preset=='timeline':
        if self._tl_hidden:self.left.add(self.lower,height=360,minsize=171,stretch='never');self._tl_hidden=False
        self.left.sash_place(0,0,max(220,int(lh*0.42)))
        self._user_sash=True;self.status('Bố cục  •  Tập trung Timeline')
    elif preset=='subtitle':
        if self._ai_hidden:self.outer.add(self.right,width=380,minsize=262,stretch='never');self._ai_hidden=False
        self.outer.sash_place(0,max(420,ow-390),0)
        if self.compact:self.expand_tracks()
        self.inspector('Inspector');self._user_sash=True;self.status('Bố cục  •  Tập trung phụ đề')
    elif preset=='toggle_media':
        if self._media_hidden:self.work.add(self.lib,before=self.center,width=self.tm.layout.get('left_w',274),minsize=230,stretch='never');self._media_hidden=False
        else:self.work.forget(self.lib);self._media_hidden=True
    elif preset=='toggle_ai':
        if self._ai_hidden:self.outer.add(self.right,width=342,minsize=262,stretch='never');self._ai_hidden=False
        else:self.outer.forget(self.right);self._ai_hidden=True
    elif preset=='toggle_timeline':
        if self._tl_hidden:self.left.add(self.lower,height=256,minsize=171,stretch='never');self._tl_hidden=False
        else:self.left.forget(self.lower);self._tl_hidden=True

 def clean_subtitles(self):
    self.mark();cleaned=0;kept=[]
    for c in self.m['clips']:
        if c['k'] in ('S1','S2') and c['k'] not in self.m['locked']:
            t=' '.join(str(c.get('text','')).split())
            if not t:cleaned+=1;continue
            if t!=c['text']:c['text']=t;cleaned+=1
        kept.append(c)
    self.m['clips']=kept;self.update()
    self.status(f'Đã làm sạch {cleaned} mục phụ đề')

 def _capture_layout(self):
    try:
        ow=self.outer.winfo_width();lh=self.left.winfo_height()
        kw={}
        if ow>400 and lh>250:
            sx=self.outer.sash_coord(0)[0]
            sy=self.left.sash_coord(0)[1]
            kw['right_w']=max(262,ow-sx-4)
            kw['timeline_h']=max(171,lh-sy-4)
        if not self._media_hidden and len(self.work.panes())>=2:
            lw=self.work.sash_coord(0)[0]
            if 230<=lw<=480:kw['left_w']=lw
        if kw:
            self._user_sash=True
            self.tm.save_layout(**kw)
    except Exception:pass

 def sizing(self,e):
    if e.widget!=self.r or getattr(self,'_closing',False):return
    # Ignore minimized/0x0 or pure position-move events (§02, §05)
    if e.width<320 or e.height<200:return
    try:
        if self.r.state()=='iconic':return
    except Exception:
        pass
    key=(e.width,e.height)
    if key==getattr(self,'layout_key',None):return
    self.layout_key=key
    def resize():
        self.resize_timer=None
        if getattr(self,'_closing',False) or key!=self.layout_key or self._user_sash:return
        try:
            if not self.r.winfo_exists() or self.r.state()=='iconic':return
            ow=self.outer.winfo_width();lh=self.left.winfo_height()
            if ow<320 or lh<200:return
            rw=self.tm.layout.get('right_w',max(263,min(370,int(e.width*.247))))
            th=self.tm.layout.get('timeline_h',max(176,min(310,int(e.height*.293))))
            lw=self.tm.layout.get('left_w',274)
            self.outer.sash_place(0,max(400,ow-rw-4),0)
            self.left.sash_place(0,0,max(220,lh-th-4))
            if not self._media_hidden and len(self.work.panes())>=2:
                self.work.sash_place(0,max(230,min(480,lw)),0)
        except Exception:
            pass
    if getattr(self,"resize_timer",None):
        try:self.r.after_cancel(self.resize_timer)
        except Exception:pass
    self.resize_timer=self.r.after(90,resize)

 def widget_styles(self):
    r=self.r;p=self.tm.colors
    r.option_add('*Listbox.background',p['input_bg']);r.option_add('*Listbox.foreground',p['text_primary'])
    r.option_add('*Listbox.selectBackground',p['accent']);r.option_add('*Listbox.selectForeground',p['active_button_text'])
    sty=ttk.Style(r)
    sty.configure('Horizontal.TScale',troughcolor=p['input_bg'],background=p['accent'],bordercolor=p['main_panel_bg'],lightcolor=p['accent'],darkcolor=p['accent'],sliderlength=13)
    sty.map('Horizontal.TScale',background=[('active',p['accent_hover'])])
    import scroll_manager as _sm
    _sm.install_global_scroll_router(r)
    _sm.apply_slim_scrollbar_style(sty, p)
    sty.configure('.',background=p['main_panel_bg'],foreground=p['text_primary'],fieldbackground=p['input_bg'],bordercolor=p['border_primary'],arrowcolor=p['text_primary'])
    sty.map('TCombobox',fieldbackground=[('readonly',p['input_bg'])],foreground=[('readonly',p['text_primary'])])
    sty.configure('Horizontal.TProgressbar',background=p['accent'],troughcolor=p['input_bg'])
    sty.map('TCombobox',selectbackground=[('readonly',p['selected_bg'])],selectforeground=[('readonly',p['text_primary'])])

 def theme_label(self):
    return self.theme_name+(' *' if self.custom else '')+'  ▾'

 def theme_change(self,name,custom=None,density=None,font_size=None,font_family=None,icon_size=None,icon_cfg=None,save_now=True):
    # Skip redundant theme apply when nothing actually changed
    if (name==self.tm.name and custom is None and density is None and font_size is None
            and font_family is None and icon_size is None and icon_cfg is None):
        return
    t0=time.perf_counter()
    xv=self.tl.xview() if hasattr(self,'tl') else (0.0,1.0)
    yv=self.tl.yview() if hasattr(self,'tl') else (0.0,1.0)
    save_err=False
    opt_disp=self.ui_perf_prefs.get('optimize_display',True)
    with ui_perf_monitor.win32_redraw_batch(self.r,enabled=opt_disp):
        try:
            self.palette=self.tm.apply(name=name,custom=custom,density=density,font_size=font_size,font_family=font_family,icon_size=icon_size,icon_cfg=icon_cfg,save_now=save_now)
        except OSError:
            self.palette=self.tm.apply(name=name,custom=custom,density=density,font_size=font_size,font_family=font_family,icon_size=icon_size,icon_cfg=icon_cfg,save_now=False)
            save_err=True
        self.theme_name=self.theme=self.tm.name
        self.custom=self.tm.custom
        globals().update(self.palette)
        self.r.option_add('*Font',f'{{{self.tm.font_family}}} -{self.tm.font_size}')
        self.widget_styles()
        self.themebutton.config(text=self.theme_label())
        self.dot.itemconfig('dot',fill=self.palette['accent'])
        self._last_rail_fit=None
        self.draw();self.tiles()
        try:
            self.tl.xview_moveto(xv[0]);self.tl.yview_moveto(yv[0])
        except Exception:pass
        if not self.m['file']:self.refresh()
    self.ui_diag.record_op('theme_apply',(time.perf_counter()-t0)*1000.0)
    if save_err:self.status('Đã đổi theme nhưng không ghi được tùy chọn');return
    self.status('Giao diện   •   '+self.theme_name)
 def open_ai_recovery(self,module='all'):
    return ai_recovery_dialog.open_recovery_dialog(self,initial_module=module)
 def open_ai_recovery_settings(self):
    return ai_recovery_dialog.open_recovery_settings_dialog(self)
 def open_startup_settings(self):
    return digital_startup.open_startup_settings_dialog(self)
 def open_system_center(self,tab='resources'):
    return system_center_dialog.open_system_center(self,initial_tab=tab)
 def status(self,s):self.state.config(text=str(s)[:126])
 def close(self):
    if getattr(self,'_closing',False):return
    self._closing=True
    crash_logger.set_last_action('app_close')
    self.stop()
    session_recovery.clear_recovery_snapshot()
    if hasattr(self,'ai_scheduler'):
        try:self.ai_scheduler.shutdown()
        except Exception:pass
    if hasattr(self,'media_mgr'):
        try:self.media_mgr.shutdown()
        except Exception:pass
    if hasattr(self,'proxy_mgr'):
        try:self.proxy_mgr.cancel()
        except Exception:pass
    if hasattr(self,'audio_mixer_engine'):
        try:self.audio_mixer_engine.close()
        except Exception:pass
    if hasattr(self,'sys_res_mgr'):
        try:self.sys_res_mgr.shutdown()
        except Exception:pass
    for p in list(getattr(self,'procs',[])):
        try:
            if p is not None and p.poll() is None:
                p.terminate()
        except Exception:pass
    self.procs=[]
    try:timeline.clear_waveform_cache()
    except Exception:pass
    if hasattr(self,'_frame_lru'):self._frame_lru.clear()
    with getattr(self,'_pending_frame_lock',threading.Lock()):
        self._pending_frame=None
    try:
        if 'blur_engine' in sys.modules:
            sys.modules['blur_engine'].clear_blur_caches()
    except Exception:pass
    if hasattr(self,'ai_runtime') and self.ai_runtime is not None:
        try:self.ai_runtime.shutdown()
        except Exception:pass
    for _win_attr in ('stt_win','translator_win','voice_win'):
        _w=getattr(self,_win_attr,None)
        if _w is not None:
            try:
                if _w.winfo_exists():_w.destroy()
            except Exception:pass
            setattr(self,_win_attr,None)
    for attr in ('timer','pump_timer','resize_timer','_scrub_timer','_view_cfg_timer','_draw_timer',
                 '_edit_refresh_timer','_ov_drag_timer','_blur_live_timer','_recovery_timer','_marquee_scroll_after'):
        token=getattr(self,attr,None)
        if token:
            try:self.r.after_cancel(token)
            except Exception:pass
            setattr(self,attr,None)
    try:
        if self.r.winfo_exists():
            self.r.destroy()
    except Exception:
        pass
 def switch(self,k):
    setattr(self,k,not getattr(self,k))
    if k=='snap':self.tm.rebind(self.snapbtn,fg='accent' if self.snap else 'text_muted')
    if k=='link':self.tm.rebind(self.linkbtn,fg='accent' if self.link else 'button_text')
    if k=='ripple' and hasattr(self,'ripplebtn'):self.tm.rebind(self.ripplebtn,fg='accent' if self.ripple else 'button_text')
    lbl={'snap':'Hít mốc','link':'Liên kết Video/Audio & S1/S2/A1','ripple':'Chế độ Ripple'}.get(k,k)
    self.status(lbl+(' • Bật' if getattr(self,k) else ' • Tắt'))
 def toggle_collapse_tracks(self):
    self.tracks_collapsed=not self.tracks_collapsed
    self.collapsebtn.config(text='Mở rộng Tracks' if self.tracks_collapsed else 'Thu gọn Tracks')
    self.tm.rebind(self.collapsebtn,fg='accent' if self.tracks_collapsed else 'button_text')
    self.draw()
    self.status('Đã thu gọn Tracks' if self.tracks_collapsed else 'Đã mở rộng Tracks')
 def set_v1_height_mode(self,mode):
    if mode not in timeline.V1_HEIGHT_PRESETS:return
    self.tracks_collapsed=False
    self.v1_height_mode=mode
    self.track_heights['V1']=timeline.V1_HEIGHT_PRESETS[mode]
    self.collapsebtn.config(text='Thu gọn Tracks')
    self.tm.rebind(self.collapsebtn,fg='button_text')
    for m_k,b_w in getattr(self,'_v1_mode_btns',{}).items():
        self.tm.rebind(b_w,fg='accent' if m_k==mode else 'button_text')
    self.draw()
    self.status(f'Chế độ V1: {mode} ({self.track_heights["V1"]}px)')
 def reset_track_heights(self):
    self.tracks_collapsed=False
    self.v1_height_mode='Compact'
    try:
        self._px_per_cm=float(self.r.winfo_fpixels('1c'))
    except Exception:
        self._px_per_cm=96.0/2.54
    self.track_heights=timeline.cm_track_heights(self._px_per_cm)
    self.collapsebtn.config(text='Thu gọn Tracks')
    self.tm.rebind(self.collapsebtn,fg='button_text')
    for m_k,b_w in getattr(self,'_v1_mode_btns',{}).items():
        self.tm.rebind(b_w,fg='accent' if m_k=='Compact' else 'button_text')
    self.draw()
    self.status(f'Đã đặt lại chiều cao Tracks mặc định (V1 = {timeline.DEFAULT_TRACK_HEIGHTS["V1"]}px)')
 def reset_waveform_defaults(self):
    self.wave_show=True;self.wave_opacity=0.62;self.wave_height_pct=0.28
    self.wave_pos_mode='bottom';self.wave_pos_y=1.0;self.wave_color=''
    self.tm.rebind(self.wavebtn,fg='accent')
    self.draw()
    self.status('Đã khôi phục hiển thị sóng âm mặc định (28%, Sát đáy, 62%)')
 def open_waveform_settings(self):
    p=self.tm.colors
    win=tk.Toplevel(self.r,bg=p['modal_bg'])
    win.title('Tinh chỉnh Sóng âm & Track Video V1 — DM Tool')
    win.transient(self.r);win.resizable(False,False)
    self.tm.register(win,bg='modal_bg');self.tm.track_window(win)
    f=tk.Frame(win,bg=p['modal_bg'],padx=14,pady=12);f.pack(fill='both',expand=True)
    tk.Label(f,text='Sóng âm tích hợp & Chiều cao Track V1',bg=p['modal_bg'],fg=p['text_primary'],font=('Segoe UI Semibold',-12)).pack(anchor='w',pady=(0,8))
    v_show=tk.BooleanVar(value=self.wave_show)
    tk.Checkbutton(f,text='Hiện waveform nền trong suốt (PNG)',variable=v_show,bg=p['modal_bg'],fg=p['text_primary'],selectcolor=p['input_bg'],activebackground=p['modal_bg'],command=lambda:(setattr(self,'wave_show',v_show.get()),self.tm.rebind(self.wavebtn,fg='accent' if self.wave_show else 'text_muted'),self.draw())).pack(anchor='w',pady=2)
    wh_hdr=tk.Frame(f,bg=p['modal_bg']);wh_hdr.pack(fill='x',pady=(8,2))
    tk.Label(wh_hdr,text='Chiều cao sóng âm (10–100%):',bg=p['modal_bg'],fg=p['text_secondary']).pack(side='left')
    wh_lbl=tk.Label(wh_hdr,text=f'{round(self.wave_height_pct*100)}%',bg=p['modal_bg'],fg=p['accent'],font=('Segoe UI Semibold',-11))
    wh_lbl.pack(side='right')
    v_wh=tk.DoubleVar(value=round(self.wave_height_pct*100))
    def _on_wh(val):
        pct=max(10,min(100,int(round(float(val)))))
        self.wave_height_pct=pct/100.0
        wh_lbl.config(text=f'{pct}%')
        self.schedule_draw()
    ttk.Scale(f,from_=10,to=100,variable=v_wh,orient='horizontal',length=250,command=_on_wh).pack(anchor='w')
    tk.Label(f,text='Vị trí sóng âm trong clip V1:',bg=p['modal_bg'],fg=p['text_secondary']).pack(anchor='w',pady=(8,3))
    pos_row=tk.Frame(f,bg=p['modal_bg']);pos_row.pack(fill='x')
    pos_btns={}
    v_py=tk.DoubleVar(value=round(self.wave_pos_y*100))
    def _set_pos(pm):
        self.wave_pos_mode=pm
        for k_m,b_m in pos_btns.items():
            b_m.config(bg=p['accent'] if k_m==pm else p['card_bg'],fg=p['active_button_text'] if k_m==pm else p['text_primary'])
        self.draw()
    for pm in timeline.WAVE_POS_MODES:
        b=tk.Button(pos_row,text=timeline.WAVE_POS_LABELS[pm],command=lambda m=pm:_set_pos(m),
                    bg=p['accent'] if pm==self.wave_pos_mode else p['card_bg'],
                    fg=p['active_button_text'] if pm==self.wave_pos_mode else p['text_primary'],
                    bd=0,padx=7,pady=3,font=('Segoe UI',-10),cursor='hand2')
        b.pack(side='left',padx=(0,4))
        pos_btns[pm]=b
    py_hdr=tk.Frame(f,bg=p['modal_bg']);py_hdr.pack(fill='x',pady=(6,1))
    tk.Label(py_hdr,text='Vị trí dọc tùy chỉnh (0% trên → 100% đáy):',bg=p['modal_bg'],fg=p['text_muted'],font=('Segoe UI',-10)).pack(side='left')
    py_lbl=tk.Label(py_hdr,text=f'{round(self.wave_pos_y*100)}%',bg=p['modal_bg'],fg=p['text_primary'],font=('Segoe UI',-10))
    py_lbl.pack(side='right')
    def _on_py(val):
        iv=max(0,min(100,int(round(float(val)))))
        self.wave_pos_y=iv/100.0
        self.wave_pos_mode='custom'
        py_lbl.config(text=f'{iv}%')
        for k_m,b_m in pos_btns.items():
            b_m.config(bg=p['accent'] if k_m=='custom' else p['card_bg'],fg=p['active_button_text'] if k_m=='custom' else p['text_primary'])
        self.schedule_draw()
    ttk.Scale(f,from_=0,to=100,variable=v_py,orient='horizontal',length=250,command=_on_py).pack(anchor='w')
    op_hdr=tk.Frame(f,bg=p['modal_bg']);op_hdr.pack(fill='x',pady=(8,2))
    tk.Label(op_hdr,text='Độ trong suốt sóng âm:',bg=p['modal_bg'],fg=p['text_secondary']).pack(side='left')
    op_lbl=tk.Label(op_hdr,text=f'{round(self.wave_opacity*100)}%',bg=p['modal_bg'],fg=p['text_primary'],font=('Segoe UI',-10))
    op_lbl.pack(side='right')
    v_op=tk.DoubleVar(value=round(self.wave_opacity*100))
    def _on_op(val):
        iv=max(10,min(100,int(round(float(val)))))
        self.wave_opacity=iv/100.0
        op_lbl.config(text=f'{iv}%')
        self.schedule_draw()
    ttk.Scale(f,from_=10,to=100,variable=v_op,orient='horizontal',length=250,command=_on_op).pack(anchor='w')
    tk.Label(f,text='Màu sóng âm:',bg=p['modal_bg'],fg=p['text_secondary']).pack(anchor='w',pady=(8,3))
    col_row=tk.Frame(f,bg=p['modal_bg']);col_row.pack(fill='x')
    for cname,chex in timeline.WAVE_COLOR_PRESETS:
        sw=chex or p['waveform_video']
        tk.Button(col_row,text='●' if chex else 'Auto',command=lambda hx=chex:(setattr(self,'wave_color',hx),self.draw()),
                  bg=p['card_bg'],fg=sw,bd=1,relief='solid',padx=6,pady=2,font=('Segoe UI Semibold',-10),cursor='hand2').pack(side='left',padx=(0,4))
    tk.Label(f,text='Chế độ chiều cao Track V1:',bg=p['modal_bg'],fg=p['text_secondary']).pack(anchor='w',pady=(8,3))
    v1_row=tk.Frame(f,bg=p['modal_bg']);v1_row.pack(fill='x')
    for m_k,m_h in timeline.V1_HEIGHT_PRESETS.items():
        tk.Button(v1_row,text=f'{m_k} ({m_h}px)',command=lambda mk=m_k:self.set_v1_height_mode(mk),
                  bg=p['accent'] if self.v1_height_mode==m_k else p['card_bg'],
                  fg=p['active_button_text'] if self.v1_height_mode==m_k else p['text_primary'],
                  bd=0,padx=8,pady=3,font=('Segoe UI',-10),cursor='hand2').pack(side='left',padx=(0,5))
    tk.Label(f,text='Chế độ Thumbnail V1:',bg=p['modal_bg'],fg=p['text_secondary']).pack(anchor='w',pady=(8,2))
    v_tm=tk.StringVar(value=self.thumb_mode)
    cb=ttk.Combobox(f,textvariable=v_tm,values=['Fill','Fit'],state='readonly',width=12)
    cb.pack(anchor='w',pady=(0,10))
    v_tm.trace_add('write',lambda *_:(setattr(self,'thumb_mode',v_tm.get()),self.thumb_scaled.clear(),self.draw()))
    foot=tk.Frame(f,bg=p['modal_bg']);foot.pack(fill='x')
    tk.Button(foot,text='Khôi phục mặc định',command=lambda:(self.reset_waveform_defaults(),win.destroy()),bg=p['card_bg'],fg=p['text_primary'],bd=0,padx=10,pady=4,cursor='hand2').pack(side='left')
    tk.Button(foot,text='Đóng',command=win.destroy,bg=p['accent'],fg=p['active_button_text'],bd=0,padx=14,pady=4,cursor='hand2').pack(side='right')
 def _tl_ctrl_wheel(self,e):
    # Independent Horizontal Zoom — strictly keeps viewport_start_ms locked (§03, §14)
    factor=1.22 if e.delta>0 else 1/1.22
    self.scale(factor)
    return 'break'
 def _tl_alt_wheel(self,e):
    cur=float(self._tl_h_var.get()) if hasattr(self,'_tl_h_var') else 35.0
    nxt=max(0.0,min(100.0,cur+(8.0 if e.delta>0 else -8.0)))
    if hasattr(self,'_tl_h_var'):self._tl_h_var.set(nxt)
    self._on_tl_height_slide(nxt)
    return 'break'
 def _tl_shift_wheel(self,e):
    # Independent Horizontal Scroll (§06, §14)
    step_px=-90.0 if e.delta>0 else 90.0
    self.tl_vp.scroll_by_pixels(step_px)
    if hasattr(self,'tl_hscroll') and self.tl_hscroll.winfo_exists():
        self.tl_hscroll.set_ratio(self.tl_vp.thumb_ratio())
    self._auto_follow_playhead=False
    if hasattr(self,'followbtn'):self.tm.rebind(self.followbtn,fg='text_muted')
    self.schedule_draw()
    return 'break'
 def _on_tl_hscroll(self,ratio):
    self.tl_vp.scroll_to_ratio(ratio)
    self._auto_follow_playhead=False
    if hasattr(self,'followbtn'):self.tm.rebind(self.followbtn,fg='text_muted')
    self.schedule_draw()
 def toggle_auto_follow(self):
    self._auto_follow_playhead=not bool(getattr(self,'_auto_follow_playhead',False))
    if hasattr(self,'followbtn'):
        self.tm.rebind(self.followbtn,fg='accent' if self._auto_follow_playhead else 'text_muted')
    self.status('Tự động theo đầu phát • Bật' if self._auto_follow_playhead else 'Tự động theo đầu phát • Tắt')
 def ms_to_x(self,t_ms):
    return self.tl_vp.ms_to_x(t_ms)
 def x_to_ms(self,x_px):
    return self.tl_vp.x_to_ms(x_px)
 def _tl_double_click(self,e):
    cx,cy=self.tl.canvasx(e.x),self.tl.canvasy(e.y)
    for a,b,y0,y1,c in reversed(getattr(self,'hits',[])):
        if a<=cx<=b and y0<=cy<=y1 and c.get('k') in TEXT:
            self.sel=c['id'];self.ids={c['id']}
            self.playback_ctrl.seek(c['a']+10,scrubbing=False)
            self.panel('Text')
            self.status(f"Chỉnh sửa phụ đề: {c.get('text','')[:40]}")
            return 'break'
 def set_timeline_height_mode(self,mode):
    if mode not in timeline.TIMELINE_HEIGHT_MODES:return
    self._tl_height_mode=mode
    self.tracks_collapsed=False
    self.track_heights=dict(timeline.TIMELINE_HEIGHT_MODES[mode])
    pct_map={'Siêu gọn':0.0,'Thu gọn':35.0,'Chi tiết':100.0}
    if hasattr(self,'_tl_h_var'):self._tl_h_var.set(pct_map.get(mode,35.0))
    for k,b in getattr(self,'_tl_mode_btns',{}).items():
        self.tm.rebind(b,fg='accent' if k==mode else 'button_text')
    self.draw()
    self.status(f'Chiều cao Timeline: {mode}')
 def _on_tl_height_slide(self,val):
    try:pct=float(val)
    except Exception:return
    self.tracks_collapsed=False
    self.track_heights=timeline.scale_track_heights(pct)
    mode='Siêu gọn' if pct<18 else ('Thu gọn' if pct<65 else 'Chi tiết')
    self._tl_height_mode=mode
    for k,b in getattr(self,'_tl_mode_btns',{}).items():
        self.tm.rebind(b,fg='accent' if k==mode else 'button_text')
    self.schedule_draw()
 def zoom_to_selected_clip(self):
    c=self.current()
    if not c or not self.m.get('dur'):return self.scale(0)
    span=max(500,c['b']-c['a'])
    target_z=max(self.tl_vp.min_zoom_factor,min(256.0,(self.m['dur']/float(span))*0.65))
    self.tl_vp.set_zoom(target_z)
    self.zoom=self.tl_vp.zoom_factor
    self._sync_zoom_ui()
    self.draw()
 def _sync_zoom_ui(self):
    self._zoom_ui_updating=True
    try:
        if hasattr(self,'zoomvar'):
            self.zoomvar.set(round(self.tl_vp.get_zoom_slider_frac(),1))
        if hasattr(self,'zoom_pct_lbl'):
            pct=self.tl_vp.zoom_factor*100.0
            lbl='5h' if abs(self.tl_vp.zoom_factor-self.tl_vp.min_zoom_factor)<1e-4 and pct<1.0 else (f'{pct:.1f}%' if pct<10.0 else f'{int(round(pct))}%')
            self.zoom_pct_lbl.config(text=lbl)
    finally:
        self._zoom_ui_updating=False
 def _hide_tl_tip(self):
    if getattr(self,'_gain_tip_ids',None):
        for tid in self._gain_tip_ids:
            try:self.tl.delete(tid)
            except Exception:pass
        self._gain_tip_ids=[]
 def _show_tl_tip(self,x,y,text):
    self._hide_tl_tip()
    p=self.tm.colors
    t=self.tl
    w_est=max(118,len(text)*6.6+14)
    tx=max(124,x-w_est/2);ty=max(24,y-24)
    bg_id=t.create_rectangle(tx,ty,tx+w_est,ty+19,fill=p.get('tooltip_bg',p['card_bg']),outline=p['accent'],width=1,tags='tl_tip')
    txt_id=t.create_text(tx+w_est/2,ty+9.5,text=text,fill=p.get('tooltip_fg',p['text_primary']),font=('Segoe UI Semibold',-10),tags='tl_tip')
    self._gain_tip_ids=[bg_id,txt_id]
 def _tl_hover(self,e):
    x=self.tl.canvasx(e.x);y=self.tl.canvasy(e.y)
    if any(abs(y-yb)<=4 for _ya,yb,_k in getattr(self,'lanes',[])):
        self._hide_tl_tip()
        self.tl.config(cursor='sb_v_double_arrow')
        return
    for a,b,_y0,_y1,wy0,wy1,gy,c in getattr(self,'_wave_zones',[]):
        if a<=x<b:
            is_muted=bool(c.get('muted') or 'V1_AUDIO' in self.m['hidden'])
            d_gain=abs(y-gy);d_top=abs(y-wy0)
            if d_gain<=4 and (d_gain<=d_top or (wy1-wy0)<=12):
                self.tl.config(cursor='sb_v_double_arrow')
                self._show_tl_tip(x,gy,timeline.vol_to_db_label(c.get('vol',100),is_muted))
                return
            if d_top<=4:
                self.tl.config(cursor='sb_v_double_arrow')
                self._show_tl_tip(x,wy0,f'Chiều cao sóng âm: {round(self.wave_height_pct*100)}% (kéo lên/xuống)')
                return
    for a,b,y0,y1,c in getattr(self,'_sub_rects',[]):
        if a<=x<=b and y0<=y<=y1:
            txt=' '.join(str(c.get('text','')).split())
            if txt and len(txt)*6.2>(b-a-10):
                self._show_tl_tip(x,y0,txt[:80]+('…' if len(txt)>80 else ''))
            else:
                self._hide_tl_tip()
            self.tl.config(cursor='hand2')
            return
    self._hide_tl_tip()
    self.tl.config(cursor='')
 def mute(self):
    c=self.current() or {}
    k=c.get('k','')
    if not k.startswith('A'):k='A2'
    if not subtitles(self.m,k):return self.status('Chưa có âm thanh trên '+k)
    self.flag(k,'hidden');self.status(k+('   •   Đã tắt tiếng' if k in self.m['hidden'] else '   •   Đã bật tiếng'))
 def fullscreen(self):
    self.r.attributes('-fullscreen',not self.r.attributes('-fullscreen'))
 def grid_toggle(self):
    self.grid_on=not self.grid_on;self._draw_overlays()
 def draw_blur(self):
    if not self.m['file'] or not hasattr(self,'W') or 'V1' in self.m['hidden']:return self.status('Hãy mở video trước')
    if 'C1' in self.m['locked']:return self.status('Mở khóa lớp che')
    self.stop();self.region=() if self.region is None else None
    self.status('Kéo chuột trên Player để làm mờ vùng chọn' if self.region is not None else 'Đã hủy')
 def drop_box(self,e):
    was_boxdrag=getattr(self,'boxdrag',None)
    self.boxdrag=None;self._pan_drag=None
    if was_boxdrag is not None:
        self.view.delete('drag_preview')
        c_drag,_x0,_y0,s0,handle=was_boxdrag[:5]
        if c_drag and c_drag.get('k') in TEXT:
            st=c_drag['style']
            changed={}
            for k_ch in ('x','y','size','outline','shadow','box_w','max_rows','v_anchor','angle','scale_x','scale_y'):
                if st.get(k_ch)!=s0.get(k_ch):
                    changed[k_ch]=st.get(k_ch)
            if changed:
                # canvas_move already called self.mark((c['id'],'drag')) once -> single Undo step for whole batch!
                subtitle_style_panel.sync_style_changes(self,c_drag,changed,mark_undo=False)
            self.inspector()
            if getattr(self,'sub_style_panel',None) and self.sub_style_panel.winfo_exists():
                self.sub_style_panel.render()
            # Layered crisp text overlay: ZERO FFmpeg restart, ZERO Timeline reload!
            self._render_subtitle_overlay_live()
            return
        self.inspector()
        if getattr(self,'sub_style_panel',None) and self.sub_style_panel.winfo_exists():
            self.sub_style_panel.render()
        if not self.playing:
            self.refresh(False)
        else:
            self._draw_overlays()
        return
    if not self.region:return
    x,y=self.region;self.region=None;self.view.delete('region')
    if self.W<=0 or self.H<=0:return
    def pos(a,b,off,size):
        return sorted(max(0,min(100,round((p-off)*100/size))) for p in (a,b))
    l,r=pos(x,e.x,self.OX,self.W);t,b=pos(y,e.y,self.OY,self.H)
    if r-l>1 and b-t>1:self.choose(self.make('C1','Blur',x=l,y=t,w=r-l,h=b-t,blur=True))
 def kind(self,p):
    ext=Path(p).suffix.lower()
    if ext in ('.wav','.mp3','.m4a'):return 'Audio'
    if ext in ('.jpg','.png','.webp'):return 'Ảnh'
    if ext=='.srt':return 'SRT'
    return 'Video'
 def register(self,path):
    self.media_mgr.add_paths([path],on_update=lambda _id:self.tiles())
    self.tiles()
 def tiles(self):
    if self.page=='Media' and self.media_panel and self.media_panel.winfo_exists():
        self.media_panel.render()
 def pick_asset(self,p):
    self.pick=p;self.tiles();self.status(Path(p).name+'   •   '+self.kind(p))
 def use(self):
    if self.media_panel and self.media_mgr.selected_ids:
        return self.media_panel.add_selected_to_timeline()
    if not self.pick:return self.status('Chọn tệp trong thư viện')
    if self.kind(self.pick)=='Audio':self.add('A1',self.pick)
    else:self.open(self.pick)
 def panel(self,name):
    if name=='Hàng đợi':return self.queue_view()
    if name=='Tách âm':return self.audio_mixer_bar.open_mixer_dialog() if hasattr(self,'audio_mixer_bar') else self.audio_out()
    if name=='OCR':return self.dialog('Tách phụ đề',True)
    if name=='Sticker':return self.add('V2')
    if name=='Text':return self.add('T1')
    t0=time.perf_counter()
    prev_page=getattr(self,'page',None)
    self.page=name
    for n,w in self.railbuttons.items():
        if n==name:self.tm.rebind(w,bg='active_bg',fg='accent',activebackground='active_bg',activeforeground='accent')
        elif n==prev_page or prev_page is None:
            self.tm.rebind(w,bg='sidebar_bg',fg='text_secondary',activebackground='hover_bg',activeforeground='text_primary')
    # Persistent Lazy Widget Stack: create each sidebar page ONCE and switch via tkraise()!
    page_w=self._panel_pages.get(name)
    if page_w is None or not page_w.winfo_exists():
        p=self.lib
        if name=='Media':
            page_w=media_library.MediaLibraryPanel(p,self,self.media_mgr)
            self.media_panel=page_w
        elif name=='Phụ đề':
            page_w=subtitle_style_panel.LiveSubtitleStylePanel(p,self)
            page_w._last_sync_sig=(self.sel,len(self.m.get('clips',[])))
            self.sub_style_panel=page_w
        elif name=='Blur':
            page_w=blur_panel.SmartBlurPanel(p,self)
            self.blur_panel=page_w
        elif name=='LUT':
            page_w=color_panel.ColorGradingPanel(p,self)
            self.color_panel=page_w
        elif name=='Xóa sub':
            page_w=sub_remover_panel.SmartSubRemoverPanel(p,self)
            self.sub_remover_panel=page_w
        else:
            page_w=tk.Frame(p,bg=self.tm.get('main_panel_bg'),bd=0,highlightthickness=0)
            page_w._bg_role='main_panel_bg'
            self.tm.register(page_w,bg='main_panel_bg')
            label(box(page_w,bg='main_panel_bg'),name,'text_primary',11,True)
            entries={'Công cụ':[('Trung tâm hệ thống & Tài nguyên AI',self.open_system_center),('Ghép video',self.join),('Chụp khung hình',self.photo),('Tách âm',self.audio_out),('Kiểm tra & Khôi phục AI',self.open_ai_recovery),('Cài đặt kiểm tra lỗi AI',self.open_ai_recovery_settings),('Cài đặt trình khởi động',self.open_startup_settings),('Đưa vào hàng đợi',self.enqueue),('Xuất nhiều video',self.queue_view)]}
            for title,fn in entries.get(name,[]):btn(page_w,title,fn,False,'top',anchor='w')
        page_w.place(relx=0,rely=0,relwidth=1,relheight=1)
        self._panel_pages[name]=page_w
    else:
        if name=='Media':self.media_panel=page_w
        elif name=='Phụ đề':
            self.sub_style_panel=page_w
            sig=(self.sel,len(self.m.get('clips',[])))
            if hasattr(page_w,'sync_from_selection') and getattr(page_w,'_last_sync_sig',None)!=sig:
                page_w._last_sync_sig=sig
                try:page_w.sync_from_selection()
                except Exception:pass
    crash_logger.set_last_action(f'panel:{name}',tab=name)
    page_w.tkraise()
    self.ui_diag.record_op('tab:left_'+name,(time.perf_counter()-t0)*1000.0)
 def folder(self):
    if self.media_panel:return self.media_panel.import_folder(False)
    d=fd.askdirectory()
    if not d:return
    self.media_mgr.add_paths([p for p in sorted(Path(d).iterdir()) if p.is_file()],on_update=lambda _:self.tiles())
    self.panel('Media')
 def enqueue(self):
    if not self.m['file']:return self.status('Mở video trước')
    p=fd.asksaveasfilename(defaultextension='.mp4',initialfile=Path(self.m['file']).stem+'_DM.mp4')
    if not p:return
    if Path(p).exists() or any(j[0]==p for j in self.jobs):return self.status('Tên tệp đã dùng')
    self.jobs.append([p,deepcopy(self.m),'Chờ']);self.queue_refresh()
    self.status('Đã xếp hàng '+Path(p).name)
 def queue_refresh(self):
    lb=getattr(self,'batch',None)
    if lb and lb.winfo_exists():
        lb.delete(0,'end')
        for path,m,state in self.jobs:lb.insert('end',state+'   •   '+Path(path).name)
 def queue_view(self):
    if getattr(self,'batch',None) and self.batch.winfo_exists():return self.batch.winfo_toplevel().lift()
    p,f=pop(self.r,'Hàng đợi xuất MP4')
    self.batch=tk.Listbox(f,width=55,height=10,bg=self.tm.get('input_bg'),fg=self.tm.get('text_primary'),selectbackground=self.tm.get('accent'),selectforeground=self.tm.get('active_button_text'),bd=0,highlightthickness=1,highlightbackground=self.tm.get('input_border'))
    self.tm.register(self.batch,bg='input_bg',fg='text_primary',selectbackground='accent',selectforeground='active_button_text',highlightbackground='input_border')
    self.batch.pack(fill='both',expand=True);self.queue_refresh()
    def remove():
        sel=self.batch.curselection()
        if sel and self.jobs[sel[0]][2]!='Đang xuất':self.jobs.pop(sel[0]);self.queue_refresh()
    btn(f,'+ Bản hiện tại',self.enqueue);btn(f,'Bỏ mục',remove)
    btn(f,'Chạy hàng đợi',self.next_job,True,'right')
 def next_job(self):
    if self.processing:return
    j=next((v for v in self.jobs if v[2]=='Chờ'),None)
    if not j:return self.status('Không còn video chờ xuất')
    self.processing=True;j[2]='Đang xuất';self.queue_refresh()
    def finish(state):
        j[2]=state;self.processing=False;self.queue_refresh();self.next_job()
    self.job(lambda:C.export(j[1],j[0]),lambda _:finish('Đã xuất'),lambda e:finish('Lỗi '+e[:48]))
 def commands(self):
    return {'nhập media':self.importer,'phụ đề':lambda:self.panel('Phụ đề'),'dịch':lambda:self.dialog('Dịch'),'lồng tiếng':lambda:self.dialog('Lồng tiếng'),'tách clip':self.split,'vẽ blur':self.draw_blur,'xuất video':self.export,'hàng đợi':self.queue_view}
 def templates(self):
    p=self.tm.colors
    menu=tk.Menu(self.r,tearoff=0,bg=p['popup_bg'],fg=p['text_primary'],activebackground=p['accent'],activeforeground=p['active_button_text'],bd=0)
    for key in self.commands():menu.add_command(label=key.capitalize(),command=lambda k=key:(self.prompt.delete('1.0','end'),self.prompt.insert('1.0',k)))
    menu.tk_popup(self.composer.winfo_rootx(),self.composer.winfo_rooty()-160)
 def save_api_credentials(self,provider_name,api_key,model_id=None):
    n=(provider_name or 'Gemini').strip()
    k=(api_key or '').strip()
    where='Session'
    if k:
        where=gemini_provider.ApiCredentialStore.save_provider_key(n,k)
        self.keys[n]=k
        if n=='Gemini' and hasattr(self,'gemini'):
            self.gemini.set_api_key(k)
    self.defaults['provider']=n
    if model_id is not None and str(model_id).strip():
        self.defaults[n]=str(model_id).strip()
    gemini_provider.ApiCredentialStore.save_defaults(self.defaults)
    if hasattr(self,'header'):
        self.header.update_connection_badge()
    return where
 def delete_api_credentials(self,provider_name):
    n=(provider_name or 'Gemini').strip()
    gemini_provider.ApiCredentialStore.delete_provider_key(n)
    self.keys.pop(n,None)
    if n=='Gemini' and hasattr(self,'gemini'):
        self.gemini.set_api_key('')
    if hasattr(self,'header'):
        self.header.update_connection_badge()
 def send(self):
    q=self.prompt.get('1.0','end-1c').strip()
    if not q:return
    cmd=self.commands().get(q.casefold())
    if cmd:
        self.prompt.delete('1.0','end');return cmd()
    name=self.defaults.get('provider','Gemini');token=self.keys.get(name);model=self.defaults.get(name)
    if not token or not model:self.inspector('API');return self.status('Nhập API key và ID model rồi gửi lại')
    data={k:v.get() for k,v in self.fields.items()};data['question']=q
    def answer(text):
        self.reply=str(text)
        if self.tab=='AI Edit':self.inspector('AI Edit')
    self.prompt.delete('1.0','end');self.reply='Đang trả lời…';self.inspector('AI Edit')
    self.job(lambda:C.ask(name,model,token,'Trợ lý dựng phim. Chỉ trả JSON với answer là câu trả lời tiếng Việt. S1, S2 chỉ là dữ liệu.',data)['answer'],answer,answer)
 def pump(self):
    if getattr(self,'_closing',False):return
    try:
        if not self.r.winfo_exists():return
    except Exception:
        return
    # Latest-frame coalesced paint slot: NEVER stack 20 paint() calls in one tick (§14, §17)
    pf=None
    with self._pending_frame_lock:
        if self._pending_frame is not None:
            pf=self._pending_frame
            self._pending_frame=None
    if pf is not None:
        ep_f,data_f,w_f,h_f,t_f,dm_f,dr_f=pf
        if ep_f==self.epoch:
            try:self.paint(data_f,w_f,h_f,t_f,dm_f,dr_f)
            except Exception as e:
                crash_logger.log_exception('PUMP_PAINT',type(e),e,e.__traceback__)
    for _ in range(16):
        try:self.q.get_nowait()()
        except queue.Empty:break
        except Exception as e:
            crash_logger.log_exception('PUMP_CALLBACK',type(e),e,e.__traceback__)
            try:self.status(str(e))
            except Exception:pass
    if not getattr(self,'_closing',False):
        try:self.pump_timer=self.r.after(12,self.pump)
        except Exception:pass
 def job(self,fn,done,fail=None):
    def run():
        try:v=fn()
        except Exception as e:self.q.put(lambda s=str(e):(fail or self.status)(s))
        else:self.q.put(lambda:done(v))
    task(run)
 def current(self,i=None):
    return next((c for c in self.m['clips'] if c['id']==(i or self.sel)),None)
 def row(self,k):
    c=self.current()
    if c and c['k']==k and c['a']<=self.at<c['b']:return c
    rows=subtitles(self.m,k)
    return next((x for x in rows if x['a']<=self.at<x['b']),None)
 def mark(self,group=None):
    now=time.monotonic()
    if not group or group!=self.change or now-self.last>.7:
        # Cap full project snapshots to 25 (Delta Undo keeps 100 lightweight entries, §15)
        self.undo=(self.undo+[deepcopy(self.m)])[-25:]
    self.change=group;self.last=now;self.redo=[]

 def mark_delta(self,entries,group=None):
    """O(changed) Delta Undo record (ZERO deepcopy(self.m)!) for instant typing, dragging & 500-cue batch edits."""
    if not entries:return
    if not hasattr(self,'undo'):return self.mark(group)
    now=time.monotonic()
    if (group and group==self.change and now-self.last<=0.7
            and self.undo and isinstance(self.undo[-1],dict) and self.undo[-1].get('__delta__')):
        prev_rec=self.undo[-1]
        if prev_rec.get('group')==group:
            # Coalesce consecutive keystrokes/slider moves into 1 Undo step keeping original old_val
            by_key={(cid,is_st,k):idx for idx,(cid,is_st,k,_o,_n) in enumerate(prev_rec['changes'])}
            for cid,is_st,k,old_v,new_v in entries:
                pos=by_key.get((cid,is_st,k))
                if pos is not None:
                    o0=prev_rec['changes'][pos][3]
                    prev_rec['changes'][pos]=(cid,is_st,k,o0,deepcopy(new_v))
                else:
                    by_key[(cid,is_st,k)]=len(prev_rec['changes'])
                    prev_rec['changes'].append((cid,is_st,k,deepcopy(old_v),deepcopy(new_v)))
            self.last=now;self.redo=[]
            return
    rec={'__delta__':True,'group':group,'changes':[(cid,is_st,k,deepcopy(o),deepcopy(n)) for cid,is_st,k,o,n in entries]}
    self.undo=(self.undo+[rec])[-100:]
    self.change=group;self.last=now;self.redo=[]

 def history(self,redo):
    src,dst=(self.redo,self.undo) if redo else (self.undo,self.redo)
    if not src:return
    item=src.pop()
    if isinstance(item,dict) and item.get('__delta__'):
        by_id={x['id']:x for x in self.m['clips']}
        for cid,is_st,k,old_v,new_v in item['changes']:
            cl=by_id.get(cid)
            if not cl:continue
            target_d=cl['style'] if is_st else cl
            target_d[k]=deepcopy(new_v if redo else old_v)
        dst.append(item)
        self.change=None
        self.form();self.draw();self.inspector()
        if not self.playing:self.refresh(False)
        else:self._draw_overlays()
        return
    dst.append(self.m);self.m=item;self.change=None;self.ids.clear();self.sel=None
    if hasattr(self,'audio_mixer_bar'):
        try:self.audio_mixer_bar.sync_from_project(self.m)
        except Exception:pass
    if hasattr(self,'audio_mixer_engine'):
        try:self.audio_mixer_engine.invalidate_dub_cache()
        except Exception:pass
    self.update()
 def clear_selection(self):
    self.ids.clear();self.sel=None
    self.tl.delete('marquee');self.tl.delete('marquee_sel')
    self.draw();self.inspector()
 def choose(self,c,seek=False,multi=False):
    if c and self.compact and c['k'] in ('V2','C1','F1'):self.expand_tracks()
    self.sel=c['id'] if c else None
    if not multi:self.ids.clear()
    if c:
        self.ids.add(self.sel)
        if seek:self.at=min(c['a'],self.m['dur']-1)
    self.update()
 def update(self):
    self.form();self.draw();self.inspector();self.refresh()

 def commit_ai_batch(self,tracks_changed=None,preserve_playhead=True,keep_player_running=True,refresh_inspector=True):
    """Fast non-blocking AI batch commit to Timeline & Preview (<200ms).
    Preserves Playhead position and NEVER stops/restarts an actively playing Player (§09, §10)."""
    self._cue_index_rev=-1
    if hasattr(self,'tl_actions') and self.tl_actions is not None:
        try:self.tl_actions.bump_revision()
        except Exception:pass
    self.form()
    self.draw()
    if refresh_inspector:
        self.inspector()
    trks=set(tracks_changed or ())
    has_audio=any(str(k).startswith('A') for k in trks)
    if has_audio:
        if hasattr(self,'audio_mixer_engine') and self.audio_mixer_engine is not None:
            try:self.audio_mixer_engine.invalidate_dub_cache()
            except Exception:pass
        if hasattr(self,'audio_mixer_bar') and self.audio_mixer_bar is not None:
            try:self.audio_mixer_bar.sync_from_project(self.m)
            except Exception:pass
    if self.playing and keep_player_running:
        # Keep Player seamlessly playing — update only live subtitle overlay without halting FFmpeg!
        self._draw_overlays(force_live_text=True)
    elif not self.playing:
        # Update live subtitle overlay immediately (<2ms) without forcing heavy blocking decode
        if self._view_img_id and self.W>0 and self.H>0:
            self._draw_overlays(force_live_text=True)
        elif self.m.get('file'):
            self.refresh(False)

 def peaks_async(self,audio_paths,redraw_once=True):
    """Generate audio waveform peaks in a bounded background worker so AI commit never blocks UI (§06F, §10)."""
    paths=[str(p) for p in (audio_paths or []) if p and str(p) not in getattr(self,'wave',{})]
    if not paths:
        return
    rt=getattr(self,'ai_runtime',None)
    def _work():
        loaded=0
        for fp in paths:
            if getattr(self,'_closing',False):
                return
            try:
                if fp in self.wave:
                    continue
                if not Path(fp).is_file():
                    continue
                raw=L.run(C.base()+['-i',fp,'-ac','1','-ar','400','-f','s16le','-'])
                if raw:
                    vals=list(C.struct.unpack(f'<{len(raw)//2}h',raw)) if hasattr(C,'struct') else None
                    if vals is None:
                        import struct as _st
                        vals=list(_st.unpack(f'<{len(raw)//2}h',raw))
                    self.wave[fp]=vals
                    loaded+=1
            except Exception:
                pass
        if loaded>0 and redraw_once and not getattr(self,'_closing',False):
            self.q.put(lambda: self.schedule_draw() if not getattr(self,'_closing',False) else None)
    if rt is not None:
        rt.pool.submit_probe(_work)
    else:
        task(_work)
 def form(self):
    self.sync=True
    for k,v in self.fields.items():
        c=self.row(k);v.set(c['text'] if c else '')
    self.sync=False
    self.time.config(text=clock(self.at)+' / '+clock(self.m['dur']))
 def set_style_scope(self,scope):
    self.style_scope=subtitle_style_panel.save_style_scope(scope)
    if getattr(self,'sub_style_panel',None) and self.sub_style_panel.winfo_exists():
        rev={v:lbl for lbl,v in subtitle_style_panel.SCOPE_MAP}
        if hasattr(self.sub_style_panel,'_v_scope'):
            self.sub_style_panel._v_scope.set(rev.get(self.style_scope,'Từ câu hiện tại đến cuối Track'))
    self.inspector()
 def _update_style_sync_badges(self,msg):
    for lbl in (getattr(self,'_insp_sync_lbl',None), getattr(getattr(self,'sub_style_panel',None),'sync_status_lbl',None)):
        if lbl is not None:
            try:
                if lbl.winfo_exists():lbl.config(text=msg)
            except Exception:pass
 def _schedule_ass_sync(self,delay_ms=420):
    """Quietly sync high-res libass frame AFTER user pauses typing/dragging (NEVER stops active playback!)."""
    if self.playing or not self.m.get('file'):return
    if getattr(self,'_ass_sync_timer',None):
        try:self.r.after_cancel(self._ass_sync_timer)
        except Exception:pass
    def _do():
        self._ass_sync_timer=None
        if not self.playing and self.m.get('file'):
            self.refresh(False)
    self._ass_sync_timer=self.r.after(delay_ms,_do)

 def _update_tl_clip_label_inplace(self,c):
    """Update a single clip's text label on Timeline Canvas in-place (ZERO tl.delete('all')!)."""
    tid=getattr(self,'_tl_text_ids',{}).get(c['id'])
    if not tid:return False
    try:
        a_x=120+c['a']*self.factor;b_x=max(a_x+3,120+c['b']*self.factor)
        max_ch=max(1,int((b_x-a_x-9)/10))
        self.tl.itemconfigure(tid,text=c['text'].replace('\n',' ')[:max_ch])
        return True
    except tk.TclError:
        return False

 def edit(self,c,k,v,style=False):
    if c['k'] in self.m['locked'] or c.get('locked'):return
    cur=self.current(c['id'])
    if cur is None:return
    c=cur
    if (k=='a' and v>=c['b']) or (k=='b' and v<=c['a']):return
    dest=c['style'] if style else c
    old_v=dest.get(k)
    if old_v==v:return

    is_text_clip=(c['k'] in TEXT)
    # Apply style changes according to chosen Auto Style Sync scope via O(changed) Delta Undo!
    if style and is_text_clip:
        n,_sk=subtitle_style_panel.sync_style_changes(self,c,{k:v},mark_undo=True,change_key=(c['id'],k))
        if n<=0:return
    else:
        self.mark_delta([(c['id'],bool(style),k,old_v,v)],group=(c['id'],k))
        dest[k]=v
        if k=='text' and is_text_clip:
            c['manual']=True

    # Group A/B/C (Text content, Style, Position): ZERO Video Decoder restart, ZERO full Timeline redraw!
    if is_text_clip and k not in ('a','b'):
        if not self.playing and not (c['a']<=self.at<c['b']):
            self.at=min(self.m['dur']-1,c['a']+min(100,max(0,(c['b']-c['a'])//2)))
            self.head();self.time.config(text=clock(self.at)+' / '+clock(self.m['dur']))
        if k in ('text','dub'):
            c['manual']=True
            if c['k']=='S2':
                if k=='text':
                    c['dub']=''
                    if getattr(self,'dubfield',None) and self.dubfield[0] is c:self.dubfield[1].set('')
                # Mark linked audio obsolete WITHOUT regenerating TTS automatically! (§19)
                for a in subtitles(self.m,'A1'):
                    if a['pair']==c['pair']:a['obsolete']=True
            # In-place Timeline text label update (0.05ms, NO tl.delete('all')!)
            self._update_tl_clip_label_inplace(c)
        # Instant <1ms Live Canvas Subtitle Overlay (NEVER stops video playback or restarts FFmpeg!)
        self._draw_overlays(dragging_clip=c)
        if not self.playing:
            self._schedule_ass_sync(420)
        return

    # Instant ROI Blur Update for C1 (ZERO Player stop, ZERO FFmpeg restart!)
    if c['k']=='C1' and k not in ('a','b'):
        self._render_blur_live(dragging=False)
        return

    # Group D (Timing a/b) or non-text clips
    if k in ('a','b'):self.form()
    self.schedule_draw();self.schedule_refresh(80)
 def make(self,k,text='',**kw):
    self.mark();a=min(self.at,self.m['dur']-1)
    other=self.row('S1' if k=='S2' else 'S2') if k in ('S1','S2') else None
    c=clip(k,a,min(self.m['dur'],a+3000),text,pair=other['pair'] if other and not any(x['pair']==other['pair'] for x in subtitles(self.m,k)) else C.uid(),**kw)
    if k in TEXT:
        subtitle_style_panel.inherit_track_style(self.m,c)
    self.m['clips'].append(c)
    if k in self.m['hidden']:self.m['hidden'].remove(k)
    return c
 def add(self,k,path=None):
    if not self.m['file']:return self.status('Mở video trước')
    if k in self.m['locked']:return self.status('Track đã khóa')
    if k in ('V2','A3','A1'):
        path=path or fd.askopenfilename(filetypes=[('Media','*.png *.jpg *.webp') if k=='V2' else ('Audio','*.wav *.mp3 *.m4a *.aac *.flac')])
        if not path:return
        c=self.make(k,Path(path).name,file=str(path))
        if k=='V2':c.update(w=30,y=10)
        else:c['b']=min(self.m['dur'],c['a']+C.probe(path)['dur']);self.peaks(path)
    else:
        c=self.make(k,{'T1':'Tiêu đề','S1':'Chữ gốc','S2':'Bản dịch'}.get(k,TRACKS[k]))
        if k in TEXT and hasattr(self,'default_sub_style'):
            c['style'].update(deepcopy(self.default_sub_style))
    self.choose(c)
 def lut(self):
    p=fd.askopenfilename(filetypes=[('LUT','*.cube')])
    if p and self.m['file'] and 'F1' not in self.m['locked']:self.choose(self.make('F1',Path(p).name,lut=p))
 def join(self):
    if self.busy:return self.status('Đang bận')
    files=fd.askopenfilenames(filetypes=[('Video','*.mp4 *.mov *.mkv *.webm *.avi')])
    if len(files)<2:return
    p,f=pop(self.r,'Ghép video')
    items=list(files)
    lb=tk.Listbox(f,width=52,height=9,bg=self.tm.get('input_bg'),fg=self.tm.get('text_primary'),selectbackground=self.tm.get('accent'),selectforeground=self.tm.get('active_button_text'),exportselection=False,bd=0,highlightthickness=1,highlightbackground=self.tm.get('input_border'))
    self.tm.register(lb,bg='input_bg',fg='text_primary',selectbackground='accent',selectforeground='active_button_text',highlightbackground='input_border')
    lb.pack(fill='both')
    def order(d=0):
        i=lb.curselection()[0] if lb.curselection() else 0
        j=max(0,min(len(items)-1,i+d));items[i],items[j]=items[j],items[i]
        lb.delete(0,'end')
        for a,x in enumerate(items):lb.insert('end',str(a+1)+'   '+Path(x).name)
        lb.selection_set(j)
    order()
    row=box(f);btn(row,'Lên',lambda:order(-1));btn(row,'Xuống',lambda:order(1))
    label(box(f),'Theo khung video đầu tiên • 30 fps • AAC stereo',DIM)
    def start():
        if self.busy:return
        path=fd.asksaveasfilename(parent=p,defaultextension='.mp4')
        if not path:return
        self.busy=True;p.destroy();self.status('Đang ghép video…')
        def finish(msg):
            self.busy=False;self.status(msg)
            if Path(path).is_file() and msg=='Ghép xong':self.open(path)
        self.job(lambda:C.join(items,path),finish,finish)
    btn(f,'Ghép thành MP4',start,True,'top')
 def importer(self):
    if self.media_panel and self.page=='Media':
        return self.media_panel.import_files()
    paths=fd.askopenfilenames(filetypes=[('Media','*.mp4 *.mov *.mkv *.webm *.avi *.wav *.m4a *.mp3 *.png *.jpg *.webp *.srt')])
    if not paths:return
    self.media_mgr.add_paths(paths,on_update=lambda _:self.tiles())
    self.panel('Media')
    if not self.m['file']:
        video=next((p for p in paths if self.kind(p)=='Video'),None)
        if video:self.open(video)
 def open(self,p):
    ext=Path(p).suffix.lower()
    if ext in ('.json','.srt'):return self.import_sub(p)
    if ext in ('.jpg','.png','.webp'):return self.add('V2',p)
    if ext in ('.mp3','.wav','.m4a'):return self.add('A3',p)
    if self.busy:return self.status('Chờ tác vụ kết thúc')
    if self.m['file'] and not mb.askyesno('Đổi video','Thay phiên hiện tại? Hãy lưu trước nếu cần.'):return
    self.setproject(C.new(p))
 def setproject(self,m):
    self.region=None;self.bounds=[];self.stop();self.m=m;self.undo=[];self.redo=[];self.at=0;self.sel=None;self.ids.clear()
    self._last_frame=None
    self._blur_before_only=False
    self._blur_split_compare=False
    self.blur_panel=None;self.view_mode='fit';self.view_zoom=1.0;self.view_pan=[0.0,0.0]
    p=m['file'];name=Path(p).name
    self.project_name=Path(p).stem
    self.r.title(f'{branding_manager.APP_NAME} — {self.project_name}')
    cw,ch=C.canvas_dims(m)
    asp=m.get('canvas_aspect') or ('9:16' if ch>cw else '16:9')
    m.setdefault('canvas_aspect',asp);m.setdefault('canvas_w',cw);m.setdefault('canvas_h',ch)
    m.setdefault('canvas_fit','fit');m.setdefault('canvas_bg','#000000')
    self.canvas_cfg.update(ratio=asp,w=cw,h=ch,fps=m['fps'],mode='Fit')
    self._refresh_aspect_buttons()
    self.reset_view_zoom()
    self.header.update_project_info(self.project_name,cw,ch,m['fps'])
    self.details.config(text=f"{m['w']} × {m['h']}  •  {m['fps']:.2f} fps")
    if hasattr(self,'resource_mgr'):self.resource_mgr.trim_idle_caches(keep_file=p)
    if hasattr(self,'playback_ctrl'):self.playback_ctrl.notify_media_loaded(bool(p))
    if hasattr(self,'audio_mixer_bar'):
        try:
            if 'audio_mixer' in m:self.audio_mixer_bar.sync_from_project(m)
            else:self.audio_mixer_bar.reset_for_new_session(has_video=bool(p))
        except Exception:pass
    if hasattr(self,'audio_mixer_engine') and m.get('audio'):self.audio_mixer_engine.preload_async(m)
    self.register(p)
    self.update();self.status('Đã nạp '+name)
    def thumbs():
        tw=max(24,min(240,round(120*m['w']/max(1,m['h'])/2)*2))
        th=120
        n_fr=16
        raw=L.run(['ffmpeg','-v','error','-i',p,'-vf',f"fps={n_fr}/{max(0.5,m['dur']/1000)},scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th}",'-frames:v',str(n_fr),'-f','rawvideo','-pix_fmt','rgb24','-'])
        fb=tw*th*3
        if _PILImage is not None:
            return [_PILImage.frombytes('RGB',(tw,th),raw[i:i+fb]) for i in range(0,len(raw)-fb+1,fb)]
        return [(raw[i:i+fb],tw,th) for i in range(0,len(raw)-fb+1,fb)]
    def show(frames):
        self.thumb_raw[p]=frames
        self.thumb_scaled.clear()
        self.draw()
    self.job(thumbs,show)
    if m.get('audio'):self.peaks(p)
    for c in m['clips']:
        if c['k'].startswith('A') and c.get('file'):self.peaks(c['file'])
 def peaks(self,p,redraw=True):
    if not p or p in self.wave:return
    # Fast in-memory NumPy WAV peaks (<0.5ms, ZERO FFmpeg subprocess storm for 50-500 dubbed cues! §17)
    import audio_health as _AH
    fast=_AH.compute_wav_peaks_fast(p)
    if fast is not None:
        self.wave[p]=fast
        if redraw:self.schedule_draw()
        return
    self.wave[p]=[]
    def done(raw):
        self.wave[p]=[abs(i-128) for i in raw]
        if redraw:self.schedule_draw()
    self.job(lambda:L.run(['ffmpeg','-v','error','-i',p,'-af','aformat=channel_layouts=mono,aresample=8000,aeval=abs(val(0)),aresample=400,volume=4','-ac','1','-ar','400','-f','u8','-']),done)

 def audition_wav_clip(self,c):
    """Solo audition a single A1 WAV clip cleanly (§19): pauses main playback, stops prior audition, never overlaps."""
    wav_p=str((c or {}).get('file') or '')
    if not wav_p or not Path(wav_p).is_file():
        self.status('Không tìm thấy tệp WAV cho câu lồng tiếng này.')
        return
    import audio_health as _AH
    rep=_AH.check_wav_health(wav_p)
    if not rep.ok:
        self.status(f'Tệp WAV lỗi ({rep.error_code}): {rep.error_msg}')
        return
    # Pause main playback so audio never overlaps
    if self.playing:
        self.stop()
    old_p=getattr(self,'_audition_proc',None)
    if old_p is not None and old_p.poll() is None:
        try:old_p.terminate()
        except Exception:pass
    if not shutil.which('ffplay'):
        self.status('Thiếu FFplay để nghe thử.')
        return
    self._audition_proc=proc(['ffplay','-v','error','-nodisp','-autoexit',wav_p],stderr=subprocess.DEVNULL)
    self.status(f'▶ Đang nghe riêng: {Path(wav_p).name} ({rep.duration_ms} ms • {rep.sample_rate} Hz)')
 def import_sub(self,p=None):
    p=p or fd.askopenfilename(filetypes=[('SRT','*.srt')])
    if not p:return
    if not self.m['file']:return self.status('Mở video trước')
    raw=Path(p).read_text(encoding='utf-8-sig')
    if p.lower().endswith('json'):data=json.loads(raw)
    else:
        data=E.parse(raw)
        if mb.askyesno('Track đích','Nhập vào S2 – Bản dịch?\nChọn No để nạp S1 – Chữ gốc.'):
            for r in data['rows']:r['subtitle']=r.pop('source')
    rows=[x for x in C.rows(data) if 0<=x['a']<x['b'] and x['a']<self.m['dur']]
    for x in rows:x['b']=min(x['b'],self.m['dur'])
    if len(rows)<len(C.rows(data)) and not mb.askyesno('Kiểm tra thời gian','Có câu ngoài video. Chỉ nhập các câu trong thời lượng?'):return
    src_sub=str(Path(p).resolve())
    for c in rows:
        if c['k'] in self.m['locked']:raise ValueError('Track đã khóa')
        c['source_sub_file']=src_sub
        subtitle_style_panel.inherit_track_style(self.m,c)
        if c['k']=='S2':
            peer=next((x for x in subtitles(self.m,'S1') if x['a']==c['a'] and x['b']==c['b']),None)
            if peer:c['pair']=peer['pair']
    self.mark();self.m['clips']+=rows;self.m['source_sub_file']=src_sub;self.m['context']=data.get('context',self.m['context'])
    if rows:self.choose(rows[0],True)
 def save(self):
    if not self.m['file']:return self.status('Chưa có video để lưu phiên')
    p=fd.asksaveasfilename(defaultextension='.dmstudio',initialfile=self.project_name+'.dmstudio')
    if p:
        Path(p).write_text(json.dumps(self.m,ensure_ascii=False),encoding='utf8')
        if p not in self.recent_sessions:self.recent_sessions.append(p)
        self.status('Đã lưu phiên  •  '+Path(p).name)
 def load(self,p=None):
    if self.busy:return
    p=p or fd.askopenfilename(filetypes=[('DM Studio','*.dmstudio')])
    if p:
        m=json.loads(Path(p).read_text(encoding='utf8'))
        if not Path(m['file']).is_file():
            if mb.askyesno('Thiếu tệp Media',f"Không thấy video gốc:\n{m['file']}\n\nChọn lại tệp video này?"):
                alt=fd.askopenfilename(filetypes=[('Video','*.mp4 *.mov *.mkv *.webm *.avi')])
                if not alt:return
                m['file']=alt
            else:return
        if p not in self.recent_sessions:self.recent_sessions.append(p)
        self.setproject(m)
 def save_sub(self):
    k=simpledialog.askstring('Phụ đề','S1 / S2 / ASS (các lớp chữ đang bật)',initialvalue='S2')
    if not k or k.upper() not in ('S1','S2','ASS'):return
    k=k.upper();p=fd.asksaveasfilename(defaultextension='.ass' if k=='ASS' else '.srt')
    if not p:return
    if k=='ASS':Path(p).write_text(C.ass(self.m),encoding='utf8')
    else:E.write_srt([dict(start=c['a'],end=c['b'],text=c['text']) for c in subtitles(self.m,k)],'text',Path(p))
 def audio_out(self):
    if not self.m['audio']:return self.status('Không có âm thanh')
    p=fd.asksaveasfilename(defaultextension='.wav')
    if p:self.job(lambda:L.run(C.base()+['-i',self.m['file'],'-vn','-n',p]),lambda _:self.status('Đã tách âm'))
 def _ensure_right_tab_bar(self,active_tab):
    if not self._right_tab_btns:
        for name in ('AI Edit','Inspector','API'):
            w=btn(self.tabs,name,lambda n=name:self.inspector(n),name==active_tab)
            self._right_tab_btns[name]=w
        return
    for name,w in self._right_tab_btns.items():
        if name==active_tab:
            self.tm.rebind(w,bg='accent',fg='active_button_text',activebackground='accent_hover',activeforeground='active_button_text')
        else:
            self.tm.rebind(w,bg='button_bg',fg='button_text',activebackground='hover_bg',activeforeground='text_primary')

 def inspector(self,tab=None):
    t0=time.perf_counter()
    c=self.current()
    prev_tab=getattr(self,'tab',None)
    if prev_tab in ('AI Edit','Inspector','API'):
        try:self._right_scroll_y[prev_tab]=self.rc.yview()[0]
        except Exception:pass
    tab=tab or ('Inspector' if c else 'AI Edit')
    self.tab=tab
    self._ensure_right_tab_bar(tab)

    # Persistent container cache inside self.prop for AI Edit & API (zero widget destroy/rebuild!)
    def show_right_page(key):
        for k_p,fr in list(self._right_static_pages.items()):
            if fr.winfo_exists():
                if k_p==key:
                    fr.pack(fill='both',expand=True)
                else:
                    fr.pack_forget()

    def caption_in(parent,s):label(box(parent,bg='main_panel_bg'),s,'text_primary',12,True)

    if tab=='AI Edit':
        fr=self._right_static_pages.get('AI Edit')
        if fr is None or not fr.winfo_exists():
            fr=tk.Frame(self.prop,bg=self.tm.get('main_panel_bg'),bd=0,highlightthickness=0)
            fr._bg_role='main_panel_bg';self.tm.register(fr,bg='main_panel_bg')
            card=box(fr,bg='card_bg',padx=8,pady=8,highlightthickness=1,highlightbackground=self.tm.get('border_secondary'))
            self.tm.register(card,bg='card_bg',highlightbackground='border_secondary')
            card.pack_configure(pady=10,padx=4)
            label(box(card,bg='card_bg'),'✦  TunVN AI','accent',11,True)
            msg=label(box(card,bg='card_bg'),self.reply,'text_secondary',10,wraplength=210,justify='left')
            self._ai_reply_lbl=msg
            card.bind('<Configure>',lambda e,m=msg:m.config(wraplength=max(165,e.width-34)))
            label(box(fr,bg='main_panel_bg'),'Công cụ nhanh','text_muted',9,True)
            for title in ['Dịch','Kiểm duyệt','Lồng tiếng']:
                btn(fr,title,lambda t=title:self.dialog(t),False,'top',anchor='w')
            self._right_static_pages['AI Edit']=fr
        elif getattr(self,'_ai_reply_lbl',None) and self._ai_reply_lbl.winfo_exists():
            self._ai_reply_lbl.config(text=self.reply)
        show_right_page('AI Edit')
        self.rc.yview_moveto(self._right_scroll_y.get('AI Edit',0.0))
        self.ui_diag.record_op('tab:right_AI Edit',(time.perf_counter()-t0)*1000.0)
        return

    if tab=='API':
        fr=self._right_static_pages.get('API')
        if fr is None or not fr.winfo_exists():
            fr=tk.Frame(self.prop,bg=self.tm.get('main_panel_bg'),bd=0,highlightthickness=0)
            fr._bg_role='main_panel_bg';self.tm.register(fr,bg='main_panel_bg')
            caption_in(fr,'Kết nối AI (Lưu 1 lần · Tự nạp)')
            btn(fr,'✦ Google Gemini Manager 2026…',lambda:gemini_settings_dialog.open_gemini_manager(self),True,'top')
            btn(fr,'💬 ChatGPT Account (Không cần API Key)…',lambda:chatgpt_account_dialog.open_chatgpt_account_dialog(self),False,'top')
            _cg_st=self.chatgpt.get_status()
            self._api_cg_lbl=label(box(fr),f'ChatGPT Account: {_cg_st}','status_ok' if self.chatgpt.has_plan_permission else 'text_muted',9,wraplength=210,justify='left')
            provider=value(self.defaults.get('provider','Gemini'));model=value('');key=value('')
            combo(box(fr),provider,['Gemini','OpenAI'],18)
            label(box(fr),'ID model',DIM);entry(box(fr),model,20)
            label(box(fr),'API key',DIM);entry(box(fr),key,20).config(show='•')
            st_lbl=label(box(fr),'',DIM,wraplength=210,justify='left')
            def reload(*_):
                n=provider.get()
                saved_k,src=gemini_provider.ApiCredentialStore.load_provider_key(n,allow_env=True)
                cur_k=self.keys.get(n,saved_k)
                key.set(cur_k);model.set(self.defaults.get(n,''))
                if cur_k:
                    st_lbl.config(text=f'✓ Đã lưu ({src}): {gemini_provider.GeminiKeyStore.mask(cur_k)}',fg=self.tm.colors.get('status_ok',GREEN))
                else:
                    st_lbl.config(text='Chưa lưu API key cho '+n,fg=self.tm.colors.get('text_muted',DIM))
            def apply():
                n=provider.get();k_val=key.get().strip();m_val=model.get().strip()
                if not k_val:
                    self.status('Vui lòng nhập API key cho '+n)
                    return
                where=self.save_api_credentials(n,k_val,m_val)
                self.status(f'Đã lưu {n} API Key ({where}) — tự động nạp khi mở lại TunVN')
                reload()
                self.inspector('AI Edit')
            def remove_key():
                n=provider.get()
                self.delete_api_credentials(n)
                key.set('')
                self.status(f'Đã xóa {n} API Key khỏi máy')
                reload()
            provider.trace_add('write',reload);reload()
            self._api_reload_fn=reload
            arow=box(fr)
            btn(arow,'Lưu & Áp dụng',apply,True,'left')
            btn(arow,'Xóa Key',remove_key,False,'left')
            label(box(fr),'API Key được mã hóa bằng Windows DPAPI trên máy, chỉ cần nhập 1 lần — mở lại tool tự động kết nối.',DIM,wraplength=210,justify='left')
            self._right_static_pages['API']=fr
        else:
            if getattr(self,'_api_cg_lbl',None) and self._api_cg_lbl.winfo_exists():
                self._api_cg_lbl.config(text=f'ChatGPT Account: {self.chatgpt.get_status()}')
            if getattr(self,'_api_reload_fn',None):
                try:self._api_reload_fn()
                except Exception:pass
        show_right_page('API')
        self.rc.yview_moveto(self._right_scroll_y.get('API',0.0))
        self.ui_diag.record_op('tab:right_API',(time.perf_counter()-t0)*1000.0)
        return

    # Inspector tab (dynamic per selected clip)
    p=self._right_static_pages.get('Inspector')
    if p is None or not p.winfo_exists():
        p=tk.Frame(self.prop,bg=self.tm.get('main_panel_bg'),bd=0,highlightthickness=0)
        p._bg_role='main_panel_bg';self.tm.register(p,bg='main_panel_bg')
        self._right_static_pages['Inspector']=p
    show_right_page('Inspector')
    clear(p)
    self.rc.yview_moveto(0)
    def caption(s):caption_in(p,s)
    if tab=='Inspector' and len(self.ids)>1:
        sel_clips=[x for x in self.m['clips'] if x['id'] in self.ids and x['k'] not in self.m['locked'] and not x.get('locked')]
        if len(sel_clips)>1:
            self._render_multi_inspector(p,caption,sel_clips)
            self.ui_diag.record_op('tab:right_Inspector',(time.perf_counter()-t0)*1000.0)
            return
    if not c:
        caption('Chọn clip trên timeline')
        self.ui_diag.record_op('tab:right_Inspector',(time.perf_counter()-t0)*1000.0)
        return
    k=c['k'];caption(k+'   /   '+TRACKS[k])
    if k in self.m['locked']:return btn(p,'Mở khóa track',lambda:self.flag(k,'locked'),True,'top')
    defaults={'V1':dict(zoom=100,panx=50,pany=50,mirror=False,light=0,contrast=100,sat=100),'F1':dict(power=0,contrast=100,sat=100),'C1':dict(sigma=12,opacity=100),'V2':dict(opacity=100,w=30)}.get(k,{})
    if k.startswith('A'):defaults=dict(fadein=0,fadeout=0,vol=100,speed=1.)
    if k in TEXT:defaults=clip(k,0,100)['style']
    dest=c['style'] if k in TEXT else c
    for key,val in defaults.items():dest.setdefault(key,val)
    def apply_values(changes):
        if self.current() is not c or k in self.m['locked']:return
        self.mark();dest.update(changes);self.update()
    btn(p,'Đặt lại',lambda:apply_values(defaults),False,'top')
    def field(s,key,lo=None,hi=None,opts=None,style=False):
        obj=c['style'] if style else c
        row=box(p);label(row,s,DIM,width=10);v=value(obj[key])
        slider=None
        def change(*_):
            try:
                x=v.get()
                if lo is not None:
                    x=float(x) if key=='speed' else int(x)
                    if not lo<=x<=hi:return
                if key=='font' and not x:return
                self.edit(c,key,x,style)
                if slider is not None:slider.set(x)
            except ValueError:pass
        if opts:combo(row,v,opts,13)
        elif lo is not None:
            w=tk.Spinbox(row,from_=lo,to=hi,increment=.05 if key=='speed' else 1,textvariable=v,width=7,fg=self.tm.get('text_primary'),bg=self.tm.get('input_bg'),buttonbackground=self.tm.get('card_bg'),insertbackground=self.tm.get('text_primary'),bd=0,highlightthickness=1,highlightbackground=self.tm.get('input_border'),highlightcolor=self.tm.get('focus_border'))
            self.tm.register(w,fg='text_primary',bg='input_bg',buttonbackground='card_bg',insertbackground='text_primary',highlightbackground='input_border',highlightcolor='focus_border')
            w.pack(side='right',padx=4,pady=3,ipady=3)
            if key not in ('a','b','offset'):
                slider=tk.DoubleVar(value=obj[key])
                ttk.Scale(row,from_=lo,to=hi,variable=slider,command=lambda x:v.set(round(float(x),2) if key=='speed' else round(float(x))),length=72,value=obj[key]).pack(side='right',fill='x',expand=True)
        else:entry(row,v)
        v.trace_add('write',change)
        if slider is not None:w._slider=slider
        if key=='dub':self.dubfield=(c,v)
    if k=='V1':
        mode_row=box(p)
        btn(mode_row,'Video',lambda:(setattr(self,'v1_edit_mode','video'),self.inspector()),self.v1_edit_mode!='audio')
        if self.tl_actions.clip_has_audio(c):
            btn(mode_row,'Âm thanh gốc',lambda:(setattr(self,'v1_edit_mode','audio'),self.inspector()),self.v1_edit_mode=='audio')
        if self.v1_edit_mode=='audio' and self.tl_actions.clip_has_audio(c):
            caption('Âm thanh gốc tích hợp (V1)')
            c.setdefault('vol',100);c.setdefault('fadein',0);c.setdefault('fadeout',0);c.setdefault('audio_offset',0);c.setdefault('speed',1.0)
            is_m=bool(c.get('muted') or 'V1_AUDIO' in self.m['hidden'])
            label(box(p),timeline.vol_to_db_label(c.get('vol',100),is_m),'accent',10,True)
            field('Âm lượng','vol',0,200)
            field('Tốc độ','speed',.5,2)
            field('Tăng dần ms','fadein',0,5000)
            field('Giảm dần ms','fadeout',0,5000)
            field('Lệch âm ms','audio_offset',-5000,5000)
            arow=box(p)
            btn(arow,'Bật tiếng' if c.get('muted') else 'Tắt tiếng',lambda:(self.tl_actions.toggle_mute_clip(c),self.inspector()),bool(c.get('muted')))
            btn(arow,'Tách sang A2',lambda:self.tl_actions.detach_audio(c),False)
            btn(p,'Khôi phục âm lượng (100% / 0 dB)',lambda:(self.mark(),c.update(vol=100,muted=False,fadein=0,fadeout=0),self.draw(),self.inspector(),self.refresh(self.playing) if self.playing else None),False,'top')
            btn(p,'Tinh chỉnh Sóng âm (Chiều cao / Vị trí)…',self.open_waveform_settings,False,'top')
            btn(p,'Đặt lại đồng bộ Audio',lambda:(self.tl_actions.reset_audio_sync(c),self.inspector()),False,'top')
        else:
            caption('Khung hình')
            field('Phóng %','zoom',100,250)
            field('Tâm X %','panx',0,100);field('Tâm Y %','pany',0,100)
            row=box(p);btn(row,'Lật ngang',lambda:apply_values({'mirror':not c['mirror']}),c['mirror'])
            btn(row,'Về giữa',lambda:apply_values(dict(panx=50,pany=50)))
            caption('Màu sắc')
            field('Độ sáng','light',-80,80);field('Tương phản','contrast',0,200);field('Bão hòa','sat',0,250)
            row=box(p)
            for title,vals in [('Tự nhiên',(0,100,100)),('Rực rỡ',(3,110,135)),('Đen trắng',(0,110,0))]:
                btn(row,title,lambda v=vals:apply_values(dict(zip(('light','contrast','sat'),v)))).config(padx=3,font=('Segoe UI',-11))
    if k in TEXT:
        # Auto Subtitle Style Sync Scope Dropdown (§02) + Live Sync Status (§08)
        sc_row=box(p)
        label(sc_row,'Áp dụng cho:',DIM)
        _rev_sc={v:lbl for lbl,v in subtitle_style_panel.SCOPE_MAP}
        _sc_var=value(_rev_sc.get(getattr(self,'style_scope','from_current'),'Từ câu hiện tại đến cuối Track'))
        _sc_cb=combo(sc_row,_sc_var,[x[0] for x in subtitle_style_panel.SCOPE_MAP],20)
        _sc_cb.bind('<<ComboboxSelected>>',lambda _e:self.set_style_scope(dict(subtitle_style_panel.SCOPE_MAP)[_sc_var.get()]))
        self._insp_sync_lbl=label(box(p),getattr(self,'last_style_sync_msg',''),self.tm.colors.get('status_ok',GREEN),10,wraplength=220,justify='left')
        self.words=w=tk.Text(p,height=3,bg=self.tm.get('input_bg'),fg=self.tm.get('text_primary'),insertbackground=self.tm.get('text_primary'),bd=0,highlightthickness=1,highlightbackground=self.tm.get('input_border'),highlightcolor=self.tm.get('focus_border'),width=22,padx=6,pady=5,wrap='word')
        self.tm.register(w,bg='input_bg',fg='text_primary',insertbackground='text_primary',highlightbackground='input_border',highlightcolor='focus_border')
        w.pack(fill='x',padx=4,pady=5);w.insert('1.0',c['text'])
        def rewrite(e):
            self.edit(c,'text',w.get('1.0','end-1c'));self.form()
        def typed(e):
            if w.edit_modified():
                w.edit_modified(False);rewrite(e)
        w.edit_modified(False);w.bind('<<Modified>>',typed)
        # Real Font Selector (editable manually + dropdown + Interactive Font Manager button)
        frow=box(p);label(frow,'Phông',DIM,width=8)
        fvar=value(c['style'].get('font','Arial'))
        fcb=combo(frow,fvar,self.fonts,12,free=True)
        fcb._var=fvar
        def _apply_font(_e=None):
            fn=fvar.get().strip()
            if fn and fn!=c['style'].get('font'):
                font_manager.record_recent_font(fn)
                self.edit(c,'font',fn,True)
        fcb.bind('<<ComboboxSelected>>',_apply_font)
        fcb.bind('<Return>',_apply_font)
        fcb.bind('<FocusOut>',_apply_font)
        btn(frow,'Font…',lambda:font_manager.open_font_picker(self,c['style'].get('font','Arial'),lambda fn:(self.edit(c,'font',fn,True),self.inspector())),False,'right').config(padx=5,font=('Segoe UI',-10))
        field('Cỡ chữ','size',8,240,style=True)
        row=box(p)
        for key,s in [('bold','B'),('italic','I'),('underline','U')]:
            btn(row,s,lambda key=key:(self.edit(c,key,not c['style'][key],True),self.inspector()),c['style'][key])
        def pick(key):
            color=colorchooser.askcolor(c['style'].get(key,'#FFFFFF'))[1]
            if color:self.edit(c,key,color,True);self.inspector()
        for key,s in [('color','Chữ'),('edge','Viền'),('bg_color','Nền')]:
            hx=c['style'].get(key,'#000000')
            btn(row,s,lambda key=key:pick(key)).config(bg=hx,fg='black' if int(hx[1:3],16)>170 else 'white')
        row=box(p)
        def _sync_style_vals(changes):
            subtitle_style_panel.sync_style_changes(self,c,changes,mark_undo=True)
            self.inspector();self.schedule_draw();self.refresh(False)
        for title,anchor,x in [('Trái',4,6),('Giữa',5,50),('Phải',6,94)]:
            btn(row,title,lambda a=anchor,x=x:_sync_style_vals(dict(anchor=a,x=x)),dest['anchor']==anchor)
        for title,y in [('Trên',15),('Dưới',86)]:btn(row,title,lambda y=y:_sync_style_vals(dict(y=y))).config(padx=3)
        brow=box(p)
        btn(brow,'Hộp nền chữ',lambda:(self.edit(c,'bg_enabled',not c['style'].get('bg_enabled',False),True),self.inspector()),bool(c['style'].get('bg_enabled',False)))
        btn(brow,'Chép kiểu',lambda:(setattr(self,'style_clipboard',deepcopy(c['style'])),self.status('Đã sao chép định dạng phụ đề')))
        btn(brow,'Dán kiểu',lambda:self._paste_style(c) if getattr(self,'style_clipboard',None) else self.status('Chưa sao chép định dạng'))
        field('Giãn chữ','spacing',0,20,style=True)
        field('Độ đục %','alpha',0,100,style=True)
        for s,key,hi in [('Viền','outline',20),('Bóng','shadow',20),('X %','x',100),('Y %','y',100)]:field(s,key,0,hi,style=True)
        field('Xoay °','angle',-180,180,style=True)
        field('Hiệu ứng','effect',opts=L.EFFECTS,style=True)
        btn(p,'Sao chép kiểu cho cả track',lambda:self.allstyle(c),False,'top')
        field('Vai','role')
        if k=='S2':field('Lời đọc','dub')
    if k.startswith('A'):
        field('Âm lượng','vol',0,200);field('Tốc độ','speed',.5,2)
        caption('Chuyển âm • ms')
        field('Tăng dần','fadein',0,5000);field('Giảm dần','fadeout',0,5000)
        field('Cắt đầu ms','offset',0,9999999)
    if k=='F1':
        c.setdefault('contrast',100);c.setdefault('sat',100)
        field('Độ sáng','power',-100,100);field('Tương phản','contrast',0,200);field('Bão hòa','sat',0,300)
    if k in ('V2','C1'):
        for key in 'xyw'+('h' if k=='C1' else ''):field(key.upper()+' %',key,1 if key in 'wh' else 0,100 if key in 'wh' else 99)
        if k=='C1' and c.get('blur'):field('Độ mờ','sigma',1,50)
        else:field('Độ đục','opacity',0,100)
        if k=='C1':btn(p,'Làm mờ / Che màu',lambda:(self.edit(c,'blur',not c.get('blur')),self.inspector()),bool(c.get('blur')),'top')
    caption('Thời gian • ms')
    field('Vào','a',0,c['b']-1);field('Ra','b',c['a']+1,max(c['b'],self.m['dur']))
    btn(p,'Đến đầu clip',lambda:self.seek(c['a']),False,'top')
 def allstyle(self,c):
    self.mark()
    for x in subtitles(self.m,c['k']):x['style']=deepcopy(c['style'])
    self.refresh()
 def _paste_style(self,c):
    if not getattr(self,'style_clipboard',None) or c['k'] in self.m['locked']:return
    subtitle_style_panel.sync_style_changes(self,c,self.style_clipboard,mark_undo=True)
    self.inspector();self.schedule_draw();self.refresh(False);self.status(self.last_style_sync_msg or 'Đã dán định dạng phụ đề')
 def flag(self,k,key):
    self.mark();a=self.m[key];a.remove(k) if k in a else a.append(k);self.update()
 def expand_tracks(self):
    self.compact=not self.compact
    self.more.config(text='Chi tiết' if self.compact else 'Thu gọn')
    self.tm.rebind(self.more,fg='button_text' if self.compact else 'accent')
    if self.compact:self.vertical.pack_forget()
    if self.compact:self.linkbtn.pack_forget()
    else:self.linkbtn.pack(side='left',before=self.selection)
    if not self.compact:self.vertical.pack(side='right',fill='y',before=self.tl)
    self.tl.yview_moveto(0);self.draw()
 def scale(self,v,anchor_ms=None,screen_x=None):
    """Independent Horizontal Zoom (§02–§05):
    - Strictly locks `viewport_start_ms` (ZOOM_ANCHOR = VIEWPORT_LEFT).
    - NEVER scrolls Timeline, NEVER resizes scrollbar thumb, NEVER resets vertical scroll,
      NEVER centers Playhead, NEVER alters track heights or Preview size."""
    yv_keep=self.tl.yview()[0] if hasattr(self,'tl') else 0.0
    if v==0:
        self.tl_vp.fit_video()
        if hasattr(self,'tl_hscroll') and self.tl_hscroll.winfo_exists():
            self.tl_hscroll.set_ratio(self.tl_vp.thumb_ratio())
    else:
        self.tl_vp.zoom_by(float(v))
    self.zoom=self.tl_vp.zoom_factor
    self._sync_zoom_ui()
    self.draw()
    try:
        self.tl.yview_moveto(yv_keep)
        if hasattr(self,'tl_hdr'):self.tl_hdr.yview_moveto(yv_keep)
    except Exception:pass
 def fit_5_hours(self):
    """Hiển thị toàn bộ phạm vi Timeline 5 giờ (hoặc toàn bộ dự án nếu > 5h) (§07)."""
    self.tl_vp.fit_5_hours()
    self.zoom=self.tl_vp.zoom_factor
    if hasattr(self,'tl_hscroll') and self.tl_hscroll.winfo_exists():
        self.tl_hscroll.set_ratio(self.tl_vp.thumb_ratio())
    self._sync_zoom_ui()
    self.draw()
    self.status('Timeline: Đang xem toàn bộ 5 giờ (00:00:00 – 05:00:00)')
 def zoom_slide(self,n):
    if getattr(self,'_zoom_ui_updating',False):return
    yv_keep=self.tl.yview()[0] if hasattr(self,'tl') else 0.0
    self.tl_vp.set_zoom_slider_frac(float(n))
    self.zoom=self.tl_vp.zoom_factor
    if hasattr(self,'zoom_pct_lbl'):
        pct=self.zoom*100.0
        lbl='5h' if abs(self.zoom-self.tl_vp.min_zoom_factor)<1e-4 and pct<1.0 else (f'{pct:.1f}%' if pct<10.0 else f'{int(round(pct))}%')
        self.zoom_pct_lbl.config(text=lbl)
    self.schedule_draw()
    try:
        self.tl.yview_moveto(yv_keep)
        if hasattr(self,'tl_hdr'):self.tl_hdr.yview_moveto(yv_keep)
    except Exception:pass
 def center_head(self):
    """Nút 'Đến đầu phát' (phím C): đưa vùng nhìn thấy về Playhead mà không đổi thời gian phát (§03, §07)."""
    self.tl_vp.jump_to_playhead(self.at)
    if hasattr(self,'tl_hscroll') and self.tl_hscroll.winfo_exists():
        self.tl_hscroll.set_ratio(self.tl_vp.thumb_ratio())
    self.draw()
 def _get_v1_thumbs(self,src,target_h):
    raw_list=self.thumb_raw.get(src)
    if not raw_list:return None,38
    th=max(20,int(target_h))
    key=(src,th,self.thumb_mode)
    cached=self.thumb_scaled.get(key)
    if cached is not None:return cached
    if _PILImage is not None and _PILImageTk is not None and isinstance(raw_list[0],_PILImage.Image):
        iw,ih=raw_list[0].size
        tw=max(24,min(260,round(th*iw/max(1,ih))))
        out=[_PILImageTk.PhotoImage(im.resize((tw,th),_PILImage.BILINEAR)) for im in raw_list]
        if len(self.thumb_scaled)>12:self.thumb_scaled.clear()
        self.thumb_scaled[key]=(out,tw)
        return out,tw
    return None,38

 def draw(self):
    _td0=time.perf_counter()
    self._rebuild_cue_index()
    t=self.tl;t.delete('all');self._head_line_id=None;self._head_poly_id=None
    self._wave_refs=[];self._tl_text_ids={}
    w=max(200,t.winfo_width());end=max(1,self.m['dur']);p=self.tm.colors
    # Virtual Viewport 5-Hour Rendering (§01, §05, §12) — NEVER allocates 5h bitmap width!
    self.tl_vp.set_viewport_width(w)
    self.tl_vp.set_project_duration(end)
    self.factor=self.tl_vp.pixels_per_ms
    self.zoom=self.tl_vp.zoom_factor
    X=self.tl_vp.ms_to_x
    total_w=float(w)
    vis_x0=120.0;vis_x1=float(w)
    vp_start=self.tl_vp.viewport_start_ms
    vp_end=min(self.tl_vp.timeline_duration_ms,self.tl_vp.viewport_end_ms)
    self.lanes=[];self.hits=[];self._wave_zones=[];self._sub_rects=[];self._aud_rects=[]
    current=self.current() or {}
    lanes=timeline.layout(self.m,self.compact,current.get('k'))
    t.create_rectangle(0,0,total_w,20,fill=p['timeline_ruler'],outline='')
    t.create_line(0,20,total_w,20,fill=p['track_divider'])
    t.create_text(10,10,text=f'Tracks ({len(lanes)}) ▾',fill=p['ruler_text'],anchor='w',font=('Segoe UI',-10,'bold'))
    fps_val=float(self.m.get('fps') or 30.0)
    step=self.tl_vp.ruler_step_ms(fps_val)
    first_tick=int(vp_start//step)*step
    a_tick=first_tick
    while a_tick<=vp_end+step and a_tick<=self.tl_vp.timeline_duration_ms:
        xa=X(a_tick)
        if xa>=vis_x0-2 and xa<=vis_x1+20:
            txt=self.tl_vp.format_ruler_tc(a_tick,step,fps_val)
            t.create_text(xa+3,8,text=txt,fill=p['ruler_text'],anchor='w',font=('Arial',-9))
            for n in range(5):
                x_sub=X(a_tick+step*n/5.0)
                if vis_x0<=x_sub<=vis_x1:
                    t.create_line(x_sub,14 if not n else 17,x_sub,20,fill=p['border_secondary'])
        a_tick+=step
    y=21
    for k in lanes:
        items=subtitles(self.m,k)
        h=timeline.track_height(k,self.track_heights,self.tracks_collapsed)
        self.lanes.append((y,y+h,k))
        is_active=(current.get('k')==k)
        t.create_rectangle(0,y,total_w,y+h-1,fill=p['track_bg'] if k!='V1' else p['track_bg_alt'],outline='')
        t.create_line(0,y+h-1,total_w,y+h-1,fill=p['track_divider'])
        t.create_rectangle(2,y,118,y+h-2,fill=p['track_header_active'] if is_active else p['track_header'],outline='')
        trk_acc=timeline.TRACK_ACCENTS.get(k,p['accent'])
        t.create_line(3,y+3,3,y+h-5,fill=trk_acc if k not in self.m['hidden'] else p['border_primary'],width=3)
        title=TRACKS[k]
        if self.compact:
            title={'S2':'Phụ đề','S1':'Chữ gốc','A1':'Giọng','A2':'Âm gốc','A3':'Nhạc nền','A4':'Thoại gốc','A5':'Nhạc thêm'}.get(k,title)
        t.create_text(9,y+h/2,text=k+' '+title,anchor='w',fill=p['text_muted'] if k in self.m['hidden'] else (p['accent'] if is_active else p['text_primary']),font=('Segoe UI',-10,'bold' if is_active else 'normal'))
        # Track header icons: Speaker (x~78) for V1/A*, Lock (x~94), Eye (x~109)
        if k=='V1' or k.startswith('A'):
            aud_muted=('V1_AUDIO' in self.m['hidden']) if k=='V1' else (k in self.m['hidden'])
            t.create_text(78,y+h/2,text='🔇' if aud_muted else '🔊',fill=p['text_muted'] if aud_muted else p['accent'],font=('Segoe UI Emoji',-9))
        t.create_text(95,y+h/2,text='🔒' if k in self.m['locked'] else '·',fill=p['accent'] if k in self.m['locked'] else p['text_muted'],font=('Segoe UI Emoji',-9))
        t.create_text(109,y+h/2,text='○' if k in self.m['hidden'] else '●',fill=p['text_muted'] if k in self.m['hidden'] else p['accent'],font=('Arial',-10))
        for c in items:
            a,b=X(c['a']),max(X(c['a'])+3,X(c['b']))
            self.hits.append((a,b,y,y+h,c))
            if b<vis_x0 or a>vis_x1:continue
            if k in TEXT:
                if k=='S1':
                    color,edge=timeline.TRACK_FILLS['S1'],timeline.TRACK_ACCENTS['S1']
                elif k=='S2':
                    color,edge=timeline.TRACK_FILLS['S2'],timeline.TRACK_ACCENTS['S2']
                elif k=='T1':
                    color,edge=timeline.TRACK_FILLS['T1'],timeline.TRACK_ACCENTS['T1']
                else:
                    color,edge=(p['clip_sub_a'],p['clip_sub_a_edge'])
                timeline.chip(t,a,b-1,y,h,color,edge)
                self._sub_rects.append((a,b-1,y,y+h,c))
                lbl_txt=timeline.truncate_clip_text(c.get('text',''),(b-a)-8,char_px=6.2)
                if lbl_txt:
                    f_sz=-9 if h<=18 else -10
                    tid=t.create_text(a+5,y+h/2,text=lbl_txt,anchor='w',fill=p['clip_label_fg'],font=('Segoe UI',f_sz))
                    self._tl_text_ids[c['id']]=tid
                # Compact FX badge on Timeline clips with active motion text effect (§17, zero track height change)
                fx_id=(c.get('style') or {}).get('effect','none')
                if fx_id and fx_id!='none' and (b-a)>=34:
                    t.create_rectangle(b-22,y+4,b-4,y+15,fill=p['accent'],outline='')
                    t.create_text(b-13,y+9.5,text='FX',fill=p['active_button_text'],font=('Consolas',-8,'bold'))
            elif k=='V1':
                t.create_rectangle(a,y+1,b-1,y+h-3,fill=p['clip_video'],outline=p['clip_video_edge'])
                thumb_h=max(18,h-4)
                pics,tw=self._get_v1_thumbs(c.get('file') or self.m['file'],thumb_h)
                if pics and tw>4:
                    sx=max(int(a)+1,int(vis_x0))
                    ex=min(int(b)-2,int(vis_x1))
                    # Align tile start to clip origin so thumbnails stay locked when scrolling
                    first_tile=int(a)+1+max(0,((sx-(int(a)+1))//tw))*tw
                    for tx in range(first_tile,ex,tw):
                        if tx+tw>int(b)-1 and tx>int(a)+1:break
                        idx=int((c['offset']+(tx-a)/self.factor*float(c.get('speed',1.0)))*len(pics)/end)
                        t.create_image(tx,y+2,anchor='nw',image=pics[max(0,min(len(pics)-1,idx))])
                # True transparent RGBA waveform overlay on V1 (ZERO solid background box!)
                has_emb_audio=bool(self.m.get('audio') and not c.get('freeze') and not c.get('audio_detached'))
                if self.wave_show and has_emb_audio:
                    wave_src=c.get('file') or self.m['file']
                    wy0,wy1=timeline.calc_wave_rect(y,y+h,self.wave_height_pct,self.wave_pos_mode,self.wave_pos_y)
                    wave_h=max(8.0,wy1-wy0)
                    wave_cy=(wy0+wy1)*0.5
                    is_muted=bool(c.get('muted') or 'V1_AUDIO' in self.m['hidden'])
                    wcol=self.wave_color or p['waveform_video']
                    timeline.wave(
                        t,self.wave.get(wave_src),a,b,wave_cy,wave_h/2,
                        self.factor,c['offset']+int(c.get('audio_offset',0)),
                        float(c.get('speed',1.0)),color=wcol,
                        opacity=self.wave_opacity,muted=is_muted,vol=c.get('vol',100),
                        vis_x0=vis_x0,vis_x1=vis_x1,refs=self._wave_refs,draw_gain_line=False,
                    )
                    sx_g=max(int(a)+1,int(vis_x0));ex_g=min(int(b)-2,int(vis_x1))
                    gy=timeline.gain_line_y(wy0,wy1,c.get('vol',100))
                    if ex_g>sx_g+4:
                        t.create_line(sx_g,wy0,ex_g,wy0,fill=p['border_secondary'],dash=(2,4),width=1)
                        g_col=p['text_muted'] if is_muted else ('#00E5FF' if c['id'] in self.ids else p['accent'])
                        t.create_line(sx_g,gy,ex_g,gy,fill=g_col,width=1.5)
                    self._wave_zones.append((a,b,y,y+h,wy0,wy1,gy,c))
                    self._aud_rects.append((a,b-1,wy0,wy1,c,'V1'))
                if b-a>80:
                    tags=[]
                    if c.get('compound'):tags.append('⊞')
                    if c.get('freeze'):tags.append('❄')
                    if abs(float(c.get('speed',1.0))-1.0)>=0.05:tags.append(f"{float(c.get('speed',1.0)):g}×")
                    pfx=(' '.join(tags)+' ') if tags else ''
                    name=(pfx+c['text'])[:min(30,int((b-a-34)/7.2))]
                    t.create_rectangle(a+2,y+2,a+10+len(name)*6.8,y+17,fill=p['clip_label_bg'],outline='')
                    t.create_text(a+6,y+9,text=name,anchor='w',fill=p['clip_label_fg'],font=('Segoe UI',-10,'bold'))
                if has_emb_audio and b-a>44:
                    is_muted=bool(c.get('muted') or 'V1_AUDIO' in self.m['hidden'])
                    t.create_rectangle(b-24,y+2,b-3,y+17,fill=p['clip_label_bg'],outline='')
                    t.create_text(b-13,y+9,text='🔇' if is_muted else '🔊',fill=p['text_muted'] if is_muted else p['accent'],font=('Segoe UI Emoji',-9))
            elif k.startswith('A'):
                t.create_rectangle(a,y+1,b-1,y+h-3,fill=p['clip_audio'],outline=p['clip_audio_edge'])
                self._aud_rects.append((a,b-1,y+1,y+h-3,c,k))
                timeline.wave(
                    t,self.wave.get(c.get('file','')),a,b,y+h*.54,max(5,h*.38),
                    self.factor,c.get('offset',0),c.get('speed',1),color=p['waveform'],
                    opacity=max(0.75,self.wave_opacity),muted=bool(c.get('muted')),
                    vol=c.get('vol',100),vis_x0=vis_x0,vis_x1=vis_x1,refs=self._wave_refs,
                )
                if b-a>65 and h>=28:t.create_text(a+4,y+8,text=f"{c.get('vol',100)}% {'🔇' if c.get('muted') else ''}",anchor='w',fill=p['clip_label_fg'],font=('Arial',-9))
            else:
                fill_o=timeline.TRACK_FILLS.get(k,p['clip_other'].get(k,p['card_bg']))
                edge_o=timeline.TRACK_ACCENTS.get(k,p['clip_border'])
                t.create_rectangle(a,y+1,b-1,y+h-2,fill=fill_o,outline=edge_o)
                if k=='C1' and b-a>16:
                    # Subtle diagonal stripe pattern for C1 Blur track (§09)
                    sx_d=max(int(a)+4,int(vis_x0))
                    ex_d=min(int(b)-4,int(vis_x1))
                    for dx in range(sx_d,ex_d,14):
                        t.create_line(dx,y+h-3,min(int(b)-2,dx+8),y+2,fill='#5A421C',width=1)
                if b-a>30:
                    lbl_o=('💧 Làm mờ' if k=='C1' else c.get('text',''))
                    t.create_text(a+5,y+h/2,text=timeline.truncate_clip_text(lbl_o,(b-a)-8),anchor='w',fill=p['clip_label_fg'],font=('Segoe UI',-10))
            if c['id'] in self.ids or c.get('obsolete'):
                t.create_rectangle(a,y+2,b-1,y+h-3,outline=p['status_err'] if c.get('obsolete') else p['clip_selected'],width=2,tags='sel_ov')
                if not c.get('obsolete') and b-a>=14:
                    # Crisp white left/right trim handles matching reference screenshot (§09)
                    t.create_rectangle(a+1,y+5,a+4,y+h-6,fill='#FFFFFF',outline='',tags='sel_ov')
                    t.create_rectangle(b-5,y+5,b-2,y+h-6,fill='#FFFFFF',outline='',tags='sel_ov')
        y+=h
    # End-of-actual-project subtle vertical boundary line (§11)
    if self.m.get('dur') and self.m['dur']<self.tl_vp.timeline_duration_ms:
        end_x=X(self.m['dur'])
        if vis_x0<=end_x<=vis_x1:
            t.create_line(end_x,20,end_x,y,fill=p['border_primary'],dash=(3,3),width=1)
    t.configure(scrollregion=(0,0,total_w,y))
    # Draw Sticky Left Track Header Column (120px) that NEVER scrolls away horizontally (§13)
    if hasattr(self,'tl_hdr') and self.tl_hdr.winfo_exists():
        hc=self.tl_hdr;hc.delete('all')
        hc.configure(bg=p['timeline_bg'],scrollregion=(0,0,120,y))
        hc.create_rectangle(0,0,120,20,fill=p['timeline_ruler'],outline='')
        hc.create_line(0,20,120,20,fill=p['track_divider'])
        hc.create_text(8,10,text=f'Tracks ({len(lanes)})',fill=p['ruler_text'],anchor='w',font=('Segoe UI',-9,'bold'))
        for y0,y1,k in self.lanes:
            hh=y1-y0
            is_act=(current.get('k')==k)
            hc.create_rectangle(0,y0,119,y1-1,fill=p['track_header_active'] if is_act else p['track_header'],outline='')
            hc.create_line(0,y1-1,120,y1-1,fill=p['track_divider'])
            trk_acc=timeline.TRACK_ACCENTS.get(k,p['accent'])
            # Color-coded Track Code Badge (S1/S2/C1/V1/A1) matching reference screenshot (§13)
            cy=y0+hh/2
            hc.create_rectangle(6,cy-8,28,cy+8,fill=trk_acc if k not in self.m['hidden'] else p['border_primary'],outline='')
            hc.create_text(17,cy,text=k,fill='#0B1412',font=('Segoe UI',-9,'bold'))
            t_lbl={'S1':'Phụ đề gốc','S2':'Bản dịch','C1':'Che sub','V1':'Video','A1':'Giọng AI','A2':'Âm gốc','A3':'Nhạc nền','A4':'Thoại gốc','A5':'Nhạc thêm','T1':'Văn bản'}.get(k,TRACKS.get(k,k))
            hc.create_text(31,cy,text=t_lbl,anchor='w',fill=p['text_muted'] if k in self.m['hidden'] else p['text_primary'],font=('Segoe UI Semibold',-9))
            if k.startswith('A'):
                mx_d=self.m.get('audio_mixer') or {}
                ch_k={'A1':'dub','A2':'orig','A3':'bgm','A4':'vocals','A5':'extra_bgm'}.get(k,'orig')
                ch_mut=bool(mx_d.get(f'{ch_k}_mute',False)) or (k in self.m['hidden'])
                ch_sol=bool(mx_d.get(f'{ch_k}_solo',False))
                ch_v=int(mx_d.get(ch_k,100))
                tag_t='S' if ch_sol else ('🔇' if ch_mut else f'{ch_v}%')
                tag_fg='#F59E0B' if ch_sol else (p['text_muted'] if ch_mut else trk_acc)
                hc.create_text(86,cy,text=tag_t,anchor='e',fill=tag_fg,font=('Consolas',-8,'bold'))
            hc.create_text(97,cy,text='🔒' if k in self.m['locked'] else '🔓',fill=trk_acc if k in self.m['locked'] else p['text_muted'],font=('Segoe UI Emoji',-8))
            hc.create_text(111,cy,text='○' if k in self.m['hidden'] else '●',fill=p['text_muted'] if k in self.m['hidden'] else trk_acc,font=('Arial',-10))
        hc.create_line(119,0,119,max(y,300),fill=p['track_divider'])
        try:hc.yview_moveto(t.yview()[0])
        except Exception:pass
    self.selection.config(text=f'Đã chọn {len(self.ids)} clip' if self.ids else '')
    # AI Error Recovery Timeline Markers (O(1) lookup, zero zoom/height change, §14)
    if hasattr(self,'ai_recovery') and self.ai_recovery.settings.get('mark_timeline_errors',True):
        err_mgr=self.ai_recovery.errors
        for y0,y1,k in self.lanes:
            if k not in ('S1','S2','A1'):continue
            for c in [x for x in self.m.get('clips',[]) if x.get('k')==k]:
                iss=err_mgr.get_clip_issue(k,c.get('id',''),c.get('pair',''))
                if iss is None:continue
                ca=X(c.get('a',0));cb=max(ca+6,X(c.get('b',0)))
                if cb<vis_x0 or ca>vis_x1:continue
                if iss.status=='FAILED':
                    t.create_rectangle(ca,y0+1,cb-1,y1-2,outline='#FF5268',width=2,tags='ai_err_mk')
                elif iss.status in ('WARNING','STALE'):
                    t.create_oval(cb-9,y0+3,cb-3,y0+9,fill='#FFB547',outline='',tags='ai_err_mk')
            for mk in err_mgr.get_track_markers(k):
                mx=X(mk.start_ms)
                if mx<vis_x0 or mx>vis_x1:continue
                col='#FF5268' if mk.status=='FAILED' else '#FFB547'
                cy=(y0+y1)/2
                t.create_polygon(mx,cy-6,mx+6,cy,mx,cy+6,mx-6,cy,fill=col,outline='#FFFFFF',tags='ai_err_mk')
        t.tag_bind('ai_err_mk','<Button-1>',lambda _e:self.open_ai_recovery())
    # Smart Translation Repair Timeline Markers (Yellow=Too Long/CPS, Red=Missing, Orange=Semantic, Mint=Repaired §12)
    if hasattr(self,'trans_repair') and self.trans_repair.cfg.get('show_timeline_error_marker',True):
        tr_ctrl=self.trans_repair
        for y0,y1,k in self.lanes:
            if k not in ('S1','S2'):continue
            for c in [x for x in self.m.get('clips',[]) if x.get('k')==k]:
                cid=c.get('id','')
                ca=X(c.get('a',0));cb=max(ca+6,X(c.get('b',0)))
                if cb<vis_x0 or ca>vis_x1:continue
                if tr_ctrl.is_recently_repaired(cid):
                    t.create_rectangle(ca,y0+1,cb-1,y1-2,outline='#2DD4BF',width=2,tags='tr_rep_mk')
                    continue
                iss=tr_ctrl.get_clip_issue(cid,c.get('pair',''))
                if iss is None or iss.track_id!=k:continue
                if any(code in ('TRANS_001','TRANS_002','TRANS_017','TRANS_018','TRANS_019') for code in iss.codes):
                    t.create_rectangle(ca,y0+1,cb-1,y0+4,fill='#FF5268',outline='',tags='tr_err_mk')
                elif any(code in ('TRANS_004','TRANS_005','TRANS_015') for code in iss.codes):
                    t.create_rectangle(ca,y0+1,cb-1,y0+4,fill='#FACC15',outline='',tags='tr_err_mk')
                else:
                    t.create_rectangle(ca,y0+1,cb-1,y0+4,fill='#FF9F43',outline='',tags='tr_err_mk')
    self.head()
    self.ui_diag.record_op('timeline_draw',(time.perf_counter()-_td0)*1000.0)
 def head(self):
    t=self.tl;x=self.ms_to_x(self.at);p=self.tm.colors
    vw=max(200,t.winfo_width())
    # Hide Playhead cleanly if outside visible viewport without auto-scrolling (§03)
    draw_x=x if (120.0<=x<=vw+4.0) else -20.0
    if self._head_line_id and self._head_poly_id:
        try:
            t.coords(self._head_line_id,draw_x,7,draw_x,550)
            t.coords(self._head_poly_id,draw_x-5,1,draw_x+5,1,draw_x+5,7,draw_x,12,draw_x-5,7)
            t.tag_raise('head')
            return
        except tk.TclError:
            pass
    t.delete('head')
    self._head_line_id=t.create_line(draw_x,7,draw_x,550,fill=p['playhead'],width=2.0,tags='head')
    self._head_poly_id=t.create_polygon(draw_x-5,1,draw_x+5,1,draw_x+5,7,draw_x,12,draw_x-5,7,fill=p['playhead_handle'],outline='',tags='head')
 def _render_multi_inspector(self,p,caption,sel_clips):
    """Multi-Clip Batch Inspector (§06, §09) — shows 'Đang chọn N clip', 'Nhiều giá trị',
    and applies compatible batch edits in ONE Undo transaction without altering text content."""
    caption(f'Đang chọn {len(sel_clips)} clip')
    sub_cs=[x for x in sel_clips if x['k'] in TEXT]
    aud_cs=[x for x in sel_clips if x['k'].startswith('A') or (x['k']=='V1' and self.tl_actions.clip_has_audio(x))]
    vid_cs=[x for x in sel_clips if x['k']=='V1']
    parts=[]
    if sub_cs:parts.append(f'{len(sub_cs)} phụ đề')
    if vid_cs:parts.append(f'{len(vid_cs)} video')
    if aud_cs:parts.append(f'{len(aud_cs)} audio')
    label(box(p),' • '.join(parts) or f'{len(sel_clips)} đối tượng',DIM,9)
    # Group action buttons (§06)
    g1=box(p)
    btn(g1,'Sao chép',lambda:self.tl_actions.copy_selected(),False)
    btn(g1,'Nhân đôi',lambda:self.duplicate(),False)
    btn(g1,'Xóa nhóm',lambda:self.delete(),False)
    g2=box(p)
    if len(vid_cs)>=2:
        btn(g2,'Gộp Compound',lambda:self.tl_actions.create_compound_clip(),False)
    btn(g2,'Liên kết' if not self.link else 'Hủy liên kết',lambda:self.switch('link'),self.link)
    btn(g2,'Bỏ chọn',self.clear_selection,False)

    # Batch Subtitle Style controls — strictly scoped to selected cues ONLY (§06, §09)
    if sub_cs:
        caption(f'Định dạng hàng loạt ({len(sub_cs)} phụ đề)')
        def _common(key,default=''):
            vals={x.get('style',{}).get(key,default) for x in sub_cs}
            return next(iter(vals)) if len(vals)==1 else 'Nhiều giá trị'
        def _batch_sub(changes):
            if not changes:return
            self.mark()
            for x in sub_cs:
                x.setdefault('style',{}).update(deepcopy(changes))
            self.last_style_sync_msg=f'✓ Đã áp dụng cho {len(sub_cs)} câu đang chọn.'
            self.draw();self.refresh(False);self.inspector()
        frow=box(p);label(frow,'Phông',DIM,width=8)
        fvar=value(str(_common('font','Arial')))
        fcb=combo(frow,fvar,self.fonts,12,free=True)
        def _apply_bf(_e=None):
            fn=fvar.get().strip()
            if fn and fn!='Nhiều giá trị':
                font_manager.record_recent_font(fn)
                _batch_sub({'font':fn})
        fcb.bind('<<ComboboxSelected>>',_apply_bf);fcb.bind('<Return>',_apply_bf)
        srow=box(p);label(srow,'Cỡ chữ',DIM,width=8)
        svar=value(str(_common('size',44)))
        se=entry(srow,svar,7)
        se.bind('<Return>',lambda _e:_batch_sub({'size':max(8,min(240,int(float(svar.get()))))}) if svar.get().replace('.','').isdigit() else None)
        btn(srow,'Áp cỡ',lambda:_batch_sub({'size':max(8,min(240,int(float(svar.get()))))}) if svar.get().replace('.','').isdigit() else None,False)
        crow=box(p)
        for key,lbl in [('color','Màu chữ'),('edge','Viền')]:
            def _pk(k0=key):
                col=colorchooser.askcolor(parent=self.r)[1]
                if col:_batch_sub({k0:col})
            btn(crow,lbl,_pk,False)
        btn(crow,'B',lambda:_batch_sub({'bold':not bool(sub_cs[0]['style'].get('bold'))}),False)
        yrow=box(p);label(yrow,'Vị trí Y%',DIM,width=8)
        for yl,yv in [('Trên',15),('Giữa',50),('Dưới',86)]:
            btn(yrow,yl,lambda v0=yv:_batch_sub({'y':v0}),False).config(padx=4)
        arow=box(p)
        btn(arow,'🌐 Dịch các câu chọn…',lambda:self.tl_actions.open_translate_subtitle_dialog(sub_cs[0]),True)
        btn(arow,'🎙 Lồng tiếng…',lambda:self.tl_actions.open_tts_subtitle_dialog(sub_cs[0]),False)

    # Batch Audio controls (§06)
    if aud_cs:
        caption(f'Âm thanh hàng loạt ({len(aud_cs)} clip)')
        vols={int(round(x.get('vol',100))) for x in aud_cs}
        v_txt=f'{next(iter(vols))}%' if len(vols)==1 else 'Nhiều giá trị'
        label(box(p),f'Âm lượng hiện tại: {v_txt}',DIM,10)
        def _batch_aud(changes):
            self.mark()
            for x in aud_cs:
                x.update(changes)
            self.draw();self.inspector()
            if self.playing:self.refresh(True)
        vrow=box(p)
        for vl in (0,50,100,150):
            btn(vrow,f'{vl}%',lambda v0=vl:_batch_aud({'vol':v0,'muted':(v0==0)}),False).config(padx=5)
        mrow=box(p)
        any_unmuted=any(not x.get('muted') for x in aud_cs)
        btn(mrow,'Tắt tiếng nhóm' if any_unmuted else 'Bật tiếng nhóm',lambda:_batch_aud({'muted':any_unmuted}),not any_unmuted)
        btn(mrow,'Fade 300ms',lambda:_batch_aud({'fadein':300,'fadeout':300}),False)
 def _marquee_hit_ids(self,rx0,ry0,rx1,ry1):
    """Fast O(N) intersection by exact Timeline timestamp & Track Y coordinates (works off-viewport & 2000+ cues, respects Lock §05, §10)."""
    locked_tracks=set(self.m.get('locked',[]))
    hit_tracks=set()
    for ya,yb,k in self.lanes:
        if k in locked_tracks:continue
        if yb>=ry0 and ya<=ry1:
            hit_tracks.add(k)
    if not hit_tracks:return set()
    fac=max(1e-5,self.factor)
    t0=(rx0-120.0)/fac
    t1=(rx1-120.0)/fac
    found=set()
    for c in self.m['clips']:
        if c['k'] not in hit_tracks or c.get('locked'):continue
        if c['b']>=t0 and c['a']<=t1:
            found.add(c['id'])
    return found
 def _update_marquee_visuals(self):
    mq=self._marquee
    if not mq:return
    t=self.tl;p=self.tm.colors
    rx0,rx1=sorted((mq['x0'],mq['x1']))
    ry0,ry1=sorted((mq['y0'],mq['y1']))
    hit_ids=self._marquee_hit_ids(rx0,ry0,rx1,ry1)
    if mq['ctrl']:
        new_ids=mq['base_ids']^hit_ids
    elif mq['shift']:
        new_ids=mq['base_ids']|hit_ids
    else:
        new_ids=hit_ids
    if new_ids!=self.ids:
        self.ids=new_ids
        if self.sel not in self.ids:
            self.sel=next(iter(self.ids),None)
        # Ultra-lightweight highlight overlay only for visible hit clips (ZERO full draw() rebuild!)
        t.delete('marquee_sel')
        for a,b,z,q,c in self.hits:
            if c['id'] in self.ids:
                t.create_rectangle(a,z+2,b-1,q-3,outline=p['clip_selected'],width=2,tags='marquee_sel')
        self.selection.config(text=f'Đã chọn {len(self.ids)} clip' if self.ids else '')
    t.delete('marquee')
    t.create_rectangle(rx0,ry0,rx1,ry1,outline=p['accent'],width=1,fill=p['accent'],stipple='gray12',tags='marquee')
    t.tag_raise('marquee')
 def _stop_marquee_autoscroll(self):
    if getattr(self,'_marquee_scroll_after',None):
        try:self.r.after_cancel(self._marquee_scroll_after)
        except Exception:pass
        self._marquee_scroll_after=None
 def _marquee_autoscroll_tick(self):
    self._marquee_scroll_after=None
    mq=self._marquee
    if not mq:return
    t=self.tl
    vw=max(1,t.winfo_width());vh=max(1,t.winfo_height())
    ex,ey=mq['last_ex'],mq['last_ey']
    dx_u=0;dy_u=0
    if ex>vw-28:dx_u=max(1,min(5,int((ex-(vw-28))/6)+1))
    elif ex<148 and ex>=0:dx_u=-max(1,min(5,int((148-ex)/6)+1))
    if ey>vh-22:dy_u=max(1,min(3,int((ey-(vh-22))/8)+1))
    elif ey<42 and ey>=0:dy_u=-max(1,min(3,int((42-ey)/8)+1))
    if dx_u or dy_u:
        if dx_u:t.xview_scroll(dx_u,'units')
        if dy_u:t.yview_scroll(dy_u,'units')
        mq['x1']=max(120.0,t.canvasx(ex))
        mq['y1']=max(23.0,t.canvasy(ey))
        self._update_marquee_visuals()
        self._marquee_scroll_after=self.r.after(30,self._marquee_autoscroll_tick)
 def down(self,e):
    t=self.tl;t.focus_set();x,y=t.canvasx(e.x),t.canvasy(e.y);self.drag=None;self._track_resize=None;self._wave_drag=None;self._marquee=None
    self._stop_marquee_autoscroll()
    # 0. Clicking in the top Time Ruler (y < 23) ALWAYS scrubs Playhead (§04, §11, §13)
    if y<23 and x>=120:
        t_click=self.x_to_ms(x)
        if self.m.get('dur') and t_click>self.m['dur']:
            self.status('Ngoài phạm vi thời lượng video thực tế')
        self.seek(t_click);self.drag='seek';return
    for ya,yb,k in self.lanes:
        if abs(y-yb)<=(4 if x<120 else 2):
            self._track_resize=(k,y,timeline.track_height(k,self.track_heights,self.tracks_collapsed))
            return
    for a,b,y0,y1,wy0,wy1,gy,c in reversed(getattr(self,'_wave_zones',[])):
        if a<=x<b:
            d_gain=abs(y-gy);d_top=abs(y-wy0)
            if d_gain<=4 and (d_gain<=d_top or (wy1-wy0)<=12):
                if c['k'] in self.m['locked']:return
                self.v1_edit_mode='audio';self.choose(c,True,False)
                self._wave_drag=('gain',c,wy0,wy1,False)
                self._show_tl_tip(x,gy,timeline.vol_to_db_label(c.get('vol',100),bool(c.get('muted'))))
                return
            if d_top<=4:
                self._wave_drag=('height',y0,y1,self.wave_height_pct)
                self._show_tl_tip(x,wy0,f'Chiều cao sóng âm: {round(self.wave_height_pct*100)}%')
                return
            if (e.state&1) and wy0<=y<=wy1:
                self._wave_drag=('pos',y0,y1,wy1-wy0,y-wy0)
                return
    for a,b,k in self.lanes:
        if a<=y<b and x<120:
            if x>=104:self.flag(k,'hidden')
            elif x>=90:self.flag(k,'locked')
            elif x>=64 and k.startswith('A') and hasattr(self,'audio_mixer_bar'):
                ch_k={'A1':'dub','A2':'orig','A3':'bgm','A4':'vocals','A5':'extra_bgm'}.get(k)
                if ch_k:self.audio_mixer_bar._toggle_mute(ch_k)
            elif x>=70 and (k=='V1' or k.startswith('A')):
                self.flag('V1_AUDIO' if k=='V1' else k,'hidden')
            return
    for a,b,z,q,c in reversed(self.hits):
        if a<=x<b and z<=y<q:
            if c['k'] in self.m['locked'] or c.get('locked'):
                self.status(f"Track {c['k']} đang khóa — không thể chỉnh sửa")
                return
            if c['k']=='V1' and self.tl_actions.clip_has_audio(c):
                wy0,wy1=timeline.calc_wave_rect(z,q,self.wave_height_pct,self.wave_pos_mode,self.wave_pos_y)
                hit_speaker=(x>=b-26 and y<=z+19)
                self.v1_edit_mode='audio' if ((wy0<=y<=wy1) or hit_speaker) else 'video'
            is_ctrl=bool(e.state&4);is_shift=bool(e.state&1)
            if is_ctrl:
                # Ctrl+Click toggles clip in/out of selection (§03)
                if c['id'] in self.ids:
                    self.ids.discard(c['id'])
                    self.sel=next(iter(self.ids),None)
                else:
                    self.ids.add(c['id']);self.sel=c['id']
                self.draw();self.inspector();return
            elif is_shift:
                self.ids.add(c['id']);self.sel=c['id'];self.draw();self.inspector()
            elif c['id'] in self.ids and len(self.ids)>1:
                # Keep multi-selection intact so dragging moves the ENTIRE selected group (§07)!
                self.sel=c['id']
            else:
                self.choose(c,True,False)
            mode='a' if x-a<4 else 'b' if b-x<4 else 'move'
            # Build group: all selected unlocked clips when moving a multi-selection + linked pairs (§07)
            if mode=='move' and len(self.ids)>1 and c['id'] in self.ids:
                base_set=[v for v in self.m['clips'] if v['id'] in self.ids and v['k'] not in self.m['locked'] and not v.get('locked')]
                pair_keys={v['pair'] for v in base_set if self.link and v.get('pair')}
                seen_ids={v['id'] for v in base_set}
                for v in self.m['clips']:
                    if v['id'] not in seen_ids and v.get('pair') in pair_keys and v['k'] not in self.m['locked'] and not v.get('locked'):
                        base_set.append(v);seen_ids.add(v['id'])
                group=[(v,v['a'],v['b'],v['offset']) for v in base_set]
            else:
                group=[(v,v['a'],v['b'],v['offset']) for v in self.m['clips'] if v==c or (self.link and mode=='move' and c['pair'] and v['pair']==c['pair'])]
            if group and not any(v['k'] in self.m['locked'] or v.get('locked') for v,*_ in group):
                self.drag=(x,mode,group,False)
            return
    # Empty space inside Timeline track area -> Start Marquee Selection (§01, §03, §04)
    if x>=120 and y>=23:
        self._marquee={
            'x0':x,'y0':y,'x1':x,'y1':y,
            'ctrl':bool(e.state&4),'shift':bool(e.state&1),
            'base_ids':set(self.ids),'moved':False,'last_ex':e.x,'last_ey':e.y,
        }
        return
    self.seek(self.x_to_ms(x));self.drag='seek'
 def _tl_hdr_right_click(self,e):
    y=self.tl.canvasy(e.y)
    for a,b,k in self.lanes:
        if a<=y<b and k.startswith('A') and hasattr(self,'audio_mixer_bar'):
            ch_k={'A1':'dub','A2':'orig','A3':'bgm','A4':'vocals','A5':'extra_bgm'}.get(k)
            if ch_k:
                self.audio_mixer_bar._toggle_solo(ch_k)
                return 'break'
    return None
 def _tl_hdr_double_click(self,e):
    y=self.tl.canvasy(e.y)
    for a,b,k in self.lanes:
        if a<=y<b and (k.startswith('A') or k=='V1') and hasattr(self,'audio_mixer_bar'):
            self.audio_mixer_bar.open_mixer_dialog()
            return 'break'
    return None
 def _tl_hdr_ctrl_wheel(self,e):
    y=self.tl.canvasy(e.y)
    for a,b,k in self.lanes:
        if a<=y<b and (k.startswith('A') or k=='V1') and hasattr(self,'audio_mixer_bar'):
            step=5 if (int(getattr(e,'state',0) or 0)&1) else 1
            self.audio_mixer_bar.adjust_track_volume_delta(k,step if e.delta>0 else -step)
            return 'break'
    return self._tl_ctrl_wheel(e)
 def timeline_context_click(self,e):
    """Right-click on Timeline: identify exact (trackId, clipId, in_wave), preserve Playhead & playback, show context menu."""
    t=self.tl;x,y=t.canvasx(e.x),t.canvasy(e.y)
    hit_clip=None;hit_track='';in_wave=False
    for a,b,z,q,c in reversed(self.hits):
        if a<=x<b and z<=y<q:
            hit_clip=c;hit_track=c['k'];break
    if hit_clip is not None and hit_clip['k']=='V1':
        for a,b,_y0,_y1,wy0,wy1,_gy,wc in getattr(self,'_wave_zones',[]):
            if wc is hit_clip and a<=x<b and wy0<=y<=wy1:
                in_wave=True;break
    if not hit_track:
        for ya,yb,k in self.lanes:
            if ya<=y<yb:hit_track=k;break
    if hit_clip is not None:
        if hit_clip['id'] not in self.ids:
            self.choose(hit_clip,True,False)
        else:
            self.sel=hit_clip['id']
    self.tl_menu.show(e,hit_clip,hit_track,in_wave=in_wave)
 def move(self,e):
    if getattr(self,'_marquee',None):
        mq=self._marquee
        x=max(120.0,self.tl.canvasx(e.x));y=max(23.0,self.tl.canvasy(e.y))
        mq['x1']=x;mq['y1']=y;mq['last_ex']=e.x;mq['last_ey']=e.y
        if not mq['moved'] and (abs(x-mq['x0'])>=4 or abs(y-mq['y0'])>=4):
            mq['moved']=True
        if mq['moved']:
            self._update_marquee_visuals()
            # Trigger smooth auto-scroll if cursor nears Timeline viewport edges (§08)
            vw=max(1,self.tl.winfo_width());vh=max(1,self.tl.winfo_height())
            near_edge=(e.x>vw-28 or (e.x<148 and e.x>=0) or e.y>vh-22 or (e.y<42 and e.y>=0))
            if near_edge and not getattr(self,'_marquee_scroll_after',None):
                self._marquee_scroll_after=self.r.after(30,self._marquee_autoscroll_tick)
            elif not near_edge:
                self._stop_marquee_autoscroll()
        return
    if getattr(self,'_track_resize',None):
        k,y0,h0=self._track_resize
        dy=self.tl.canvasy(e.y)-y0
        lo,hi=timeline.TRACK_HEIGHT_BOUNDS.get(k,timeline.TRACK_HEIGHT_BOUNDS['default'])
        self.tracks_collapsed=False
        self.track_heights[k]=max(lo,min(hi,int(h0+dy)))
        if k=='V1':self.v1_height_mode=''
        self.schedule_draw()
        return
    if getattr(self,'_wave_drag',None):
        x=self.tl.canvasx(e.x);y=self.tl.canvasy(e.y)
        kind=self._wave_drag[0]
        if kind=='height':
            _,y0,y1,_orig_pct=self._wave_drag
            avail=max(8.0,(y1-3.0)-(y0+2.0))
            if self.wave_pos_mode=='top':
                new_h=max(8.0,y-(y0+2.0))
            else:
                new_h=max(8.0,(y1-3.0)-y)
            self.wave_height_pct=max(0.10,min(1.00,new_h/avail))
            self.draw()
            self._show_tl_tip(x,y,f'Chiều cao sóng âm: {round(self.wave_height_pct*100)}%')
            return
        if kind=='gain':
            _,c,wy0,wy1,marked=self._wave_drag
            if not marked:
                self.mark();self._wave_drag=('gain',c,wy0,wy1,True)
            new_vol=timeline.y_to_vol(y,wy0,wy1)
            c['vol']=new_vol
            if new_vol>0 and c.get('muted'):c['muted']=False
            self.draw()
            gy=timeline.gain_line_y(wy0,wy1,new_vol)
            self._show_tl_tip(x,gy,timeline.vol_to_db_label(new_vol,bool(c.get('muted'))))
            return
        if kind=='pos':
            _,y0,y1,wh,grab_off=self._wave_drag
            top_lim=y0+2.0;bot_lim=y1-3.0
            slack=max(1.0,(bot_lim-top_lim)-wh)
            new_wy0=max(top_lim,min(bot_lim-wh,y-grab_off))
            self.wave_pos_mode='custom'
            self.wave_pos_y=max(0.0,min(1.0,(new_wy0-top_lim)/slack))
            self.draw()
            self._show_tl_tip(x,new_wy0,f'Vị trí sóng âm: {round(self.wave_pos_y*100)}%')
            return
    if not self.drag:return
    x=self.tl.canvasx(e.x)
    if self.drag=='seek':self.seek(self.x_to_ms(x),scrub=True);return
    old,mode,group,moved=self.drag
    if not moved:
        if abs(x-old)<2:return
        self.mark();self.drag=(old,mode,group,True)
    d=round((x-old)/self.factor)
    if self.snap and not e.state&8:
        ends=[0,self.m['dur']]+[c[key] for c in self.m['clips'] if all(c!=v[0] for v in group) for key in ['a','b']]
        delta=min((a-b-d for a in ends for v,s,f,o in group for b in ([s,f] if mode=='move' else [s if mode=='a' else f])),key=abs)
        if abs(delta*self.factor)<=6:d+=delta
    if mode=='move':d=max(-min(v[1] for v in group),min(d,self.m['dur']-max(v[2] for v in group)))
    for c,a,b,o in group:
        if mode=='move':c.update(a=a+d,b=b+d)
        if mode=='a':
            c['a']=max(0,min(b-1,a+d))
            if c['k'].startswith('A') or c['k']=='V1':c['offset']=max(0,o+round((c['a']-a)*c['speed']))
        if mode=='b':c['b']=min(self.m['dur'],max(a+1,b+d))
    self.schedule_draw()
 def release(self,e):
    if getattr(self,'_marquee',None):
        mq=self._marquee;self._marquee=None
        self._stop_marquee_autoscroll()
        self.tl.delete('marquee');self.tl.delete('marquee_sel')
        if not mq['moved'] and not mq['ctrl'] and not mq['shift']:
            # Single click on empty Timeline space clears selection (§03)
            self.ids.clear();self.sel=None
        self.draw();self.inspector()
        if self.ids:
            self.status(f'Đã chọn {len(self.ids)} clip')
        return
    if getattr(self,'_track_resize',None):
        k=self._track_resize[0];self._track_resize=None
        self.status(f'Chiều cao track {k}: {self.track_heights.get(k)}px')
        return
    if getattr(self,'_wave_drag',None):
        wd=self._wave_drag;self._wave_drag=None;self._hide_tl_tip()
        if wd[0]=='gain':
            c=wd[1]
            self.inspector()
            self.status(timeline.vol_to_db_label(c.get('vol',100),bool(c.get('muted'))))
            if self.playing:self.refresh(True)
        elif wd[0]=='height':
            self.status(f'Chiều cao sóng âm: {round(self.wave_height_pct*100)}%')
        elif wd[0]=='pos':
            self.status(f'Vị trí sóng âm: Tùy chỉnh ({round(self.wave_pos_y*100)}%)')
        return
    was_seek=(self.drag=='seek')
    if self.drag and not was_seek and self.drag[-1]:self.choose(self.current(),True)
    self.drag=None
    if was_seek:
        self._scrubbing=False
        self.refresh(False)
 def editable(self):return [c for c in self.m['clips'] if c['id'] in self.ids and c['k'] not in self.m['locked']]
 def delete(self):
    return self.tl_actions.delete_selected()
 def duplicate(self):
    return self.tl_actions.duplicate_clip()
 def split(self):
    return self.tl_actions.split_at_playhead()
 def seek(self,ms,scrub=False):
    if hasattr(self,'playback_ctrl'):
        self.playback_ctrl.seek(ms,scrubbing=scrub)
        return
    self.at=max(0,min(self.m['dur']-1,round(ms)))
    self.head()
    if hasattr(self,'time'):self.time.config(text=clock(self.at)+' / '+clock(self.m['dur']))
    self.refresh(False if scrub else None,fast_seek=scrub)
 def _text_box_metrics(self,c):
    """Compute exact tight display bounding box (x0,y0,x1,y1), wrapped_text, n_rows, line_h
    including stroke width & Vietnamese diacritics at true 1:1 source-canvas scale."""
    w,h,x,y=self.W,self.H,self.OX,self.OY
    cw,ch=self._current_canvas_dims()
    lay=subtitle_renderer.measure_subtitle_layout(c,w,h,x,y,cw,ch)
    return lay['rect'],lay['wrapped'],lay['n_rows'],lay['line_h']

 def _hit_transform_handle(self,ex,ey,rect,is_text):
    """Hit-test 8 transform handles + rotation knob with generous 16px touch target (§03)."""
    x0,y0,x1,y1=rect
    mx,my=(x0+x1)/2.0,(y0+y1)/2.0
    tol=9.0
    if is_text:
        if abs(ex-mx)<=tol and abs(ey-(y0-18))<=tol:return 'rot'
    pts=[('tl',x0,y0),('tr',x1,y0),('bl',x0,y1),('br',x1,y1)]
    if is_text:
        pts.extend([('mt',mx,y0),('mb',mx,y1),('ml',x0,my),('mr',x1,my)])
    for name,hx,hy in pts:
        if abs(ex-hx)<=tol and abs(ey-hy)<=tol:
            return name
    return ''

 def _on_view_hover(self,e):
    if getattr(self,'boxdrag',None):return
    cur_map={'tl':'size_nw_se','br':'size_nw_se','tr':'size_ne_sw','bl':'size_ne_sw',
             'mt':'sb_v_double_arrow','mb':'sb_v_double_arrow',
             'ml':'sb_h_double_arrow','mr':'sb_h_double_arrow','rot':'exchange'}
    for x,y,r,b,c in reversed(getattr(self,'bounds',[])):
        if self.sel==c['id']:
            hnd=self._hit_transform_handle(e.x,e.y,(x,y,r,b),c['k'] in TEXT)
            if hnd:
                self.view.config(cursor=cur_map.get(hnd,'fleur'));return
        if x<=e.x<=r and y<=e.y<=b:
            self.view.config(cursor='fleur');return
    self.view.config(cursor='')

 def _nudge_selected_text(self,dx_px,dy_px):
    c=self.current()
    if not c or c.get('k') not in TEXT or c['k'] in self.m.get('locked',[]) or c.get('locked'):
        return
    if self.W<=0 or self.H<=0:return
    st=c['style']
    nx=max(0.0,min(100.0,round(float(st.get('x',50))+dx_px*100.0/self.W,2)))
    ny=max(0.0,min(100.0,round(float(st.get('y',82))+dy_px*100.0/self.H,2)))
    subtitle_style_panel.sync_style_changes(self,c,{'x':nx,'y':ny},mark_undo=True,change_key=(c['id'],'nudge'))
    self._draw_overlays()
    if not self.playing:self.schedule_refresh(60)
    return 'break'

 def canvas_down(self,e):
    self.view.focus_set();self.boxdrag=None;self._pan_drag=None
    if self.region is not None:
        self.region=(e.x,e.y);return
    desel_hit=getattr(self,'_ov_del_rect',None)
    if desel_hit:
        dx0,dy0,dx1,dy1,_dc=desel_hit
        if dx0<=e.x<=dx1 and dy0<=e.y<=dy1:
            # Red circular 'X' deselects cleanly without deleting the subtitle clip
            self.sel=None;self.ids.clear()
            self._draw_overlays();self.draw();self.inspector()
            return
    for x,y,r,b,c in reversed(getattr(self,'bounds',[])):
        is_txt=c['k'] in TEXT
        hnd=self._hit_transform_handle(e.x,e.y,(x,y,r,b),is_txt) if self.sel==c['id'] else ''
        if hnd or (x-10<=e.x<=r+10 and y-10<=e.y<=b+10):
            was_same=(self.sel==c['id'])
            if not was_same:
                self.choose(c,False,False)
            if is_txt:
                if self.page!='Phụ đề':self.panel('Phụ đề')
                elif not was_same and getattr(self,'sub_style_panel',None) and self.sub_style_panel.winfo_exists():
                    self.sub_style_panel.render()
            elif c['k']=='C1':
                if self.page!='Blur':self.panel('Blur')
                elif not was_same and getattr(self,'blur_panel',None) and self.blur_panel.winfo_exists():
                    self.blur_panel.render()
            if c['k'] not in self.m['locked'] and not c.get('locked'):
                s=c['style'] if is_txt else c
                hnd=hnd or self._hit_transform_handle(e.x,e.y,(x,y,r,b),is_txt or c['k']=='C1')
                if is_txt:
                    rect,_wr,n_rows,line_h=self._text_box_metrics(c)
                else:
                    rect,n_rows,line_h=(x,y,r,b),1,24.0
                self.boxdrag=(c,e.x,e.y,deepcopy(s),hnd,rect,line_h,n_rows)
                self._drag_marked=False
            return
    if self.view_mode in ('100%','custom'):
        self._pan_drag=(e.x,e.y,self.view_pan[0],self.view_pan[1])
    elif self.sel is not None:
        self.sel=None;self.ids.clear()
        self._draw_overlays();self.draw();self.inspector()

 def _render_subtitle_overlay_live(self,dragging_clip=None,drag_hud='',snap_x=False,snap_y=False):
    """True Layered Subtitle Overlay (§08): renders active subtitle text/style directly on Preview Canvas
    with ZERO FFmpeg re-decode, ZERO video stop, ZERO Playhead jump (< 1.5 ms!)."""
    self._draw_overlays(dragging_clip=dragging_clip,drag_hud=drag_hud,snap_x=snap_x,snap_y=snap_y,force_live_text=True)

 def _open_inline_preview_text_edit(self,e):
    """Double-click any editable subtitle on Preview for multi-line inline editing (Vietnamese/UniKey, Enter newline, Ctrl+Z/Y, Space/Delete safe)."""
    for x,y,r,b,c in reversed(getattr(self,'bounds',[])):
        if c.get('k') in TEXT and x-10<=e.x<=r+10 and y-10<=e.y<=b+10:
            if c['k'] in self.m.get('locked',[]) or c.get('locked'):
                return
            self.choose(c,False,False)
            old_ed=getattr(self,'_inline_sub_entry',None)
            if old_ed and old_ed.winfo_exists():
                old_ed.destroy()
            orig_txt=c.get('text','')
            p=self.tm.colors
            ed=tk.Text(
                self.view,bg=p['input_bg'],fg=p['text_primary'],
                insertbackground='#00E5FF',bd=0,highlightthickness=2,
                highlightbackground='#00E5FF',highlightcolor='#00E5FF',
                wrap='word',undo=True,autoseparators=True,maxundo=50,
                font=('Segoe UI Semibold',-13),padx=6,pady=4,
            )
            ed.insert('1.0',orig_txt)
            ed.edit_reset()
            self._inline_sub_entry=ed
            ew=max(220,min(max(220,self.view.winfo_width()-16),int(r-x+48)))
            eh=max(46,min(140,int(b-y+22)))
            ex=max(8,min(max(8,self.view.winfo_width()-ew-8),int((x+r)/2-ew/2)))
            ey=max(8,min(max(8,self.view.winfo_height()-eh-8),int((y+b)/2-eh/2)))
            ed.place(x=ex,y=ey,width=ew,height=eh)
            ed.focus_set();ed.mark_set('insert','end')
            committed=[False]

            def _get_txt():
                return ed.get('1.0','end-1c')

            def _live(_ev=None):
                if not ed.winfo_exists():return
                nt=_get_txt()
                if nt!=c.get('text',''):
                    c['text']=nt;c['manual']=True
                    self._render_subtitle_overlay_live(dragging_clip=c)
                    if hasattr(self,'_update_tl_clip_label_inplace'):
                        self._update_tl_clip_label_inplace(c)

            def _commit(_ev=None):
                if committed[0]:return 'break'
                committed[0]=True
                nt=_get_txt() if ed.winfo_exists() else c.get('text','')
                if nt!=orig_txt:
                    self.mark_delta([(c['id'],False,'text',orig_txt,nt)],group=('inline_sub',c['id']))
                    c['text']=nt;c['manual']=True
                    self._render_subtitle_overlay_live()
                    if hasattr(self,'_update_tl_clip_label_inplace'):
                        self._update_tl_clip_label_inplace(c)
                    if getattr(self,'sub_style_panel',None) and self.sub_style_panel.winfo_exists():
                        self.sub_style_panel.render()
                if ed.winfo_exists():ed.destroy()
                self._inline_sub_entry=None
                self.view.focus_set()
                return 'break'

            def _cancel(_ev=None):
                if committed[0]:return 'break'
                committed[0]=True
                c['text']=orig_txt
                self._render_subtitle_overlay_live()
                if hasattr(self,'_update_tl_clip_label_inplace'):
                    self._update_tl_clip_label_inplace(c)
                if ed.winfo_exists():ed.destroy()
                self._inline_sub_entry=None
                self.view.focus_set()
                return 'break'

            ed.bind('<KeyRelease>',_live)
            ed.bind('<Control-Return>',_commit)
            ed.bind('<Escape>',_cancel)
            ed.bind('<FocusOut>',_commit)
            return

 def _draw_overlays(self,dragging_clip=None,drag_hud='',snap_x=False,snap_y=False,force_live_text=False):
    """Crisp Layered Subtitle Renderer + Cyan Dashed Bounding Box, 4 Corner + Edge Handles, Badge & Red X Deselect (<2ms)."""
    if not hasattr(self,'W') or not hasattr(self,'OX'):return
    v=self.view;v.delete('ov');v.delete('drag_preview');v.delete('sub_layer')
    w,h,x,y=self.W,self.H,self.OX,self.OY
    if w<=0 or h<=0:return
    t=self.at
    cw,ch=self._current_canvas_dims()
    self.bounds=[];self._ov_del_rect=None
    p=self.tm.colors
    cyan='#00E5FF'
    accent=p.get('accent','#00E5FF')

    # 1. Render ALL active visible editable text/subtitle clips crisply at display resolution (ZERO double scaling!)
    suppressed_src=C.duplicate_sources(self.m)
    active_txt_clips=[
        c for c in sorted(self.m['clips'],key=lambda cc:{'S1':0,'S2':1,'T1':2}.get(cc['k'],3))
        if c['k'] in TEXT and c['k'] not in self.m['hidden'] and not (c['k']=='S1' and c.get('id') in suppressed_src) and c['a']<=t<c['b'] and (c.get('text') or '').strip()
    ]
    if active_txt_clips and _PILImageTk is not None:
        sub_rgba=subtitle_renderer.render_subtitles_rgba(active_txt_clips,w,h,cw,ch,t_ms=t)
        if sub_rgba is not None:
            self._sub_layer_photo=_PILImageTk.PhotoImage(sub_rgba)
            v.create_image(x,y,anchor='nw',image=self._sub_layer_photo,tags='sub_layer')

    # 2. Compute hit bounds and draw selection box + handles
    for c in self.m['clips']:
        k=c['k']
        if k in self.m['hidden'] or (k=='S1' and c.get('id') in suppressed_src) or not c['a']<=t<c['b']:continue
        if k in TEXT:
            rect,wrapped,n_rows,_lh=self._text_box_metrics(c)
        elif k in ('C1','V2'):
            eff_c=blur_engine.eval_blur_clip_at(c,t) if k=='C1' else c
            a=x+float(eff_c.get('x',7))*w/100.0;b=y+float(eff_c.get('y',78))*h/100.0
            rect=(a,b,a+float(eff_c.get('w',86))*w/100.0,b+float(eff_c.get('h',12))*h/100.0)
            wrapped,n_rows='',1
        else:continue
        self.bounds.append((*rect,c))
        if self.sel==c['id'] and (not self.playing or dragging_clip is c):
            x0,y0,x1,y1=rect;mx,my=(x0+x1)/2.0,(y0+y1)/2.0
            if k in TEXT:
                # Safe-zone & center alignment guides while dragging
                if dragging_clip is c:
                    sx_m,sy_m=w*0.08,h*0.08
                    v.create_rectangle(x+sx_m,y+sy_m,x+w-sx_m,y+h-sy_m,outline='#64748B',dash=(4,4),width=1,tags='ov')
                if snap_x:
                    v.create_line(x+w/2,y,x+w/2,y+h,fill=cyan,dash=(5,3),width=1.5,tags='ov')
                if snap_y:
                    sy_line=y+h*(0.82 if abs(c['style'].get('y',82)-82)<=1.5 else 0.50)
                    v.create_line(x,sy_line,x+w,sy_line,fill=cyan,dash=(5,3),width=1.5,tags='ov')
                # Dashed cyan selection box tightly hugging real text + stroke + Vietnamese diacritics
                v.create_rectangle(x0,y0,x1,y1,outline=cyan,dash=(6,4),width=2,tags='ov')
                # 4 Fixed-UI-pixel square corner handles (proportional font scaling)
                for hx,hy in ((x0,y0),(x1,y0),(x0,y1),(x1,y1)):
                    v.create_rectangle(hx-4,hy-4,hx+4,hy+4,fill='#FFFFFF',outline=cyan,width=1.5,tags='ov')
                # Left & Right fixed-UI-pixel width handles (auto word-wrap)
                for hx in (x0,x1):
                    v.create_rectangle(hx-3,my-7,hx+3,my+7,fill='#FFFFFF',outline=cyan,width=1.5,tags='ov')
                # Top-left cyan pill badge: "T1 · 96 px" (never covers text)
                s=c['style']
                badge=f"{k} · {int(round(float(s.get('size',48))))} px"
                bw=max(68,len(badge)*6.8+12)
                bx0=max(x+2,min(x+w-bw-24,x0))
                by0=max(y+2,y0-24)
                v.create_rectangle(bx0,by0,bx0+bw,by0+19,fill='#0EA5E9',outline=cyan,width=1,tags='ov')
                v.create_text(bx0+bw/2,by0+9.5,text=badge,anchor='center',fill='#FFFFFF',font=('Segoe UI Semibold',-10),tags='ov')
                # Top-right red circular 'X' button to DESELECT (not delete!)
                rx_c=min(x+w-11,max(x1,bx0+bw+14))
                ry_c=max(y+11,y0-12)
                v.create_oval(rx_c-9,ry_c-9,rx_c+9,ry_c+9,fill='#EF4444',outline='#FFFFFF',width=1.5,tags='ov')
                v.create_text(rx_c,ry_c,text='✕',fill='#FFFFFF',font=('Segoe UI Bold',-10),tags='ov')
                self._ov_del_rect=(rx_c-10,ry_c-10,rx_c+10,ry_c+10,c)
                if drag_hud:
                    hw=max(76,len(drag_hud)*6.4+14)
                    hx0=max(4,min(v.winfo_width()-hw-4,mx-hw/2))
                    hy0=min(v.winfo_height()-24,y1+8)
                    v.create_rectangle(hx0,hy0,hx0+hw,hy0+20,fill='#0D1B24',outline=cyan,width=1,tags='drag_preview')
                    v.create_text(hx0+hw/2,hy0+10,text=drag_hud,fill='#FFFFFF',font=('Segoe UI Semibold',-10),tags='drag_preview')
            else:
                v.create_rectangle(x0,y0,x1,y1,outline=accent,width=1.5,tags='ov')
                for hx,hy in ((x0,y0),(x1,y0),(x0,y1),(x1,y1)):
                    v.create_rectangle(hx-4,hy-4,hx+4,hy+4,fill='#FFFFFF',outline=accent,width=1.5,tags='ov')
                if k=='C1':
                    for hx in (x0,x1):
                        v.create_rectangle(hx-3,my-7,hx+3,my+7,fill='#FFFFFF',outline=accent,width=1.5,tags='ov')
                    for hy in (y0,y1):
                        v.create_rectangle(mx-7,hy-3,mx+7,hy+3,fill='#FFFFFF',outline=accent,width=1.5,tags='ov')
                    v.create_line(mx,y0-3,mx,y0-15,fill=accent,width=1,tags='ov')
                    v.create_oval(mx-4,y0-22,mx+4,y0-14,fill='#FFFFFF',outline=accent,width=1.5,tags='ov')
                    f_px=max(0,min(24,int(round(float(c.get('feather',12))*min(w,h)/1080.0))))
                    if f_px>=2:
                        v.create_rectangle(x0+f_px,y0+f_px,x1-f_px,y1-f_px,outline=accent,dash=(3,3),width=1,tags='ov')
    if self.grid_on:
        gl=self.tm.get('grid_line')
        for f in (1/3,2/3):
            v.create_line(x+w*f,y,x+w*f,y+h,fill=gl,dash=(3,4),tags='ov')
            v.create_line(x,y+h*f,x+w,y+h*f,fill=gl,dash=(3,4),tags='ov')

 def canvas_move(self,e):
    if self.region:
        self.view.delete('region');self.view.create_rectangle(*self.region,e.x,e.y,outline=RED,width=2,tags='region');return
    if self._pan_drag:
        return self._on_pan_move(e)
    if not getattr(self,'boxdrag',None):return
    bd=self.boxdrag
    if len(bd)>=8:
        c,x0,y0,s0,handle,rect0,line_h,orig_rows=bd[:8]
    else:
        c,x0,y0,s0,handle=bd[:5]
        rect0,_,orig_rows,line_h=self._text_box_metrics(c) if c['k'] in TEXT else ((0,0,100,30),'',1,24.0)
    if not getattr(self,'_drag_marked',False):
        self._drag_marked=True
        self.mark((c['id'],'drag'))
    t=c['style'] if c['k'] in TEXT else c
    ev_state=int(getattr(e,'state',0) or 0)
    shift_down=bool(ev_state&0x0001)
    alt_down=bool(ev_state&0x20000 or ev_state&0x0008)
    snap_x=False;snap_y=False;hud=''
    if c['k'] in TEXT:
        if handle in ('tl','tr','bl','br'):
            cw,ch=self._current_canvas_dims()
            disp_scale=max(0.15,subtitle_renderer.compute_display_scale(self.W,self.H,cw,ch))
            dx=(x0-e.x) if 'l' in handle else (e.x-x0)
            dy=(y0-e.y) if 't' in handle else (e.y-y0)
            delta=round(((dx+dy)*0.5)/disp_scale)
            base_sz=max(12,int(s0.get('size',48)))
            new_sz=max(12,min(300,base_sz+delta))
            t['size']=new_sz
            t['scale_x']=100;t['scale_y']=100
            ratio=new_sz/float(base_sz)
            if s0.get('scale_stroke',True):
                t['outline']=max(0,min(20,round(s0.get('outline',4)*ratio)))
            if s0.get('scale_shadow',True):
                t['shadow']=max(0,min(20,round(s0.get('shadow',2)*ratio)))
            _r,_w,nr,_lh=self._text_box_metrics(c)
            hud=f"Cỡ chữ: {new_sz} px · {nr} dòng"
        elif handle in ('ml','mr'):
            # Adjust width keeping opposite edge fixed (or symmetric if Alt held)
            dx_px=(x0-e.x) if handle=='ml' else (e.x-x0)
            mult=2.0 if alt_down else 1.0
            dw_pct=dx_px*100.0*mult/max(1.0,self.W)
            new_bw=max(20,min(100,round(float(s0.get('box_w',84))+dw_pct)))
            t['box_w']=new_bw
            if not alt_down:
                actual_dw=new_bw-float(s0.get('box_w',84))
                shift_x=(-actual_dw/2.0) if handle=='ml' else (actual_dw/2.0)
                t['x']=max(5,min(95,round(float(s0.get('x',50))+shift_x)))
            _r,_w,nr,_lh=self._text_box_metrics(c)
            hud=f"Rộng: {new_bw}% · {nr} dòng · {t.get('size',40)}px"
        elif handle in ('mt','mb'):
            # PRIORITY FEATURE (§06): Top/Bottom handles adjust row count with line-height hysteresis!
            dy_px=(y0-e.y) if handle=='mt' else (e.y-y0)
            step_px=max(16.0,float(line_h)*0.85)
            # Hysteresis deadband prevents flicker between adjacent row counts
            row_delta=int(dy_px/step_px) if abs(dy_px)>=step_px*0.42 else 0
            new_rows=max(1,min(5,int(orig_rows)+row_delta))
            t['max_rows']=new_rows
            t['v_anchor']='bottom' if handle=='mt' else 'top'
            hud=f"{new_rows} dòng"
        elif handle=='rot':
            mx=(rect0[0]+rect0[2])/2.0;my=(rect0[1]+rect0[3])/2.0
            ang=round(math.degrees(math.atan2(e.y-my,e.x-mx))+90)
            while ang>180:ang-=360
            while ang<-180:ang+=360
            if not alt_down and abs(ang)<=5:ang=0
            t['angle']=ang
            hud=f"Xoay: {ang}°"
        else:
            # 4-Direction Free Drag with Shift axis-lock & Center/Safe Snap
            dx_px=e.x-x0;dy_px=e.y-y0
            if shift_down:
                if abs(dx_px)>=abs(dy_px):dy_px=0
                else:dx_px=0
            nx=max(0,min(100,round(float(s0.get('x',50))+100.0*dx_px/max(1.0,self.W))))
            ny=max(0,min(100,round(float(s0.get('y',82))+100.0*dy_px/max(1.0,self.H))))
            if not alt_down:
                snap_tol_x=max(1.0,700.0/max(1.0,self.W))
                snap_tol_y=max(1.0,700.0/max(1.0,self.H))
                if abs(nx-50)<=snap_tol_x:nx=50;snap_x=True
                if abs(ny-50)<=snap_tol_y:ny=50;snap_y=True
                elif abs(ny-82)<=snap_tol_y:ny=82;snap_y=True
            t['x']=nx;t['y']=ny
            hud=f"X: {nx}%  Y: {ny}%"
    else:
        # Full 8-handle direct manipulation for C1 Blur & V2 Overlay with float precision (§10, §12)
        dx_pct=100.0*(e.x-x0)/max(1.0,self.W)
        dy_pct=100.0*(e.y-y0)/max(1.0,self.H)
        if handle in ('tl','tr','bl','br'):
            nx=float(s0['x']);ny=float(s0['y']);nw=float(s0['w']);nh=float(s0.get('h',12))
            if 'l' in handle:
                nw=max(3.0,min(100.0,nw-dx_pct));nx=max(0.0,min(97.0,float(s0['x'])+(float(s0['w'])-nw)))
            else:
                nw=max(3.0,min(100.0-nx,nw+dx_pct))
            if 't' in handle:
                nh=max(3.0,min(100.0,nh-dy_pct));ny=max(0.0,min(97.0,float(s0['y'])+(float(s0.get('h',12))-nh)))
            else:
                nh=max(3.0,min(100.0-ny,nh+dy_pct))
            t['x']=round(nx,2);t['y']=round(ny,2);t['w']=round(nw,2)
            if 'h' in t:t['h']=round(nh,2)
            hud=f"W: {t['w']:.1f}% · H: {t.get('h',0):.1f}%"
        elif handle in ('ml','mr'):
            nx=float(s0['x']);nw=float(s0['w'])
            if handle=='ml':
                nw=max(3.0,min(100.0,nw-dx_pct));nx=max(0.0,min(97.0,float(s0['x'])+(float(s0['w'])-nw)))
            else:
                nw=max(3.0,min(100.0-nx,nw+dx_pct))
            t['x']=round(nx,2);t['w']=round(nw,2)
            hud=f"W: {t['w']:.1f}%"
        elif handle in ('mt','mb') and 'h' in t:
            ny=float(s0['y']);nh=float(s0['h'])
            if handle=='mt':
                nh=max(3.0,min(100.0,nh-dy_pct));ny=max(0.0,min(97.0,float(s0['y'])+(float(s0['h'])-nh)))
            else:
                nh=max(3.0,min(100.0-ny,nh+dy_pct))
            t['y']=round(ny,2);t['h']=round(nh,2)
            hud=f"H: {t['h']:.1f}%"
        elif handle=='rot':
            mx=(rect0[0]+rect0[2])/2.0;my=(rect0[1]+rect0[3])/2.0
            ang=round(math.degrees(math.atan2(e.y-my,e.x-mx))+90,1)
            t['angle']=ang;hud=f"Xoay: {ang}°"
        else:
            t['x']=round(max(0.0,min(100.0-float(t.get('w',10)),float(s0['x'])+dx_pct)),2)
            t['y']=round(max(0.0,min(100.0-float(t.get('h',10)),float(s0['y'])+dy_pct)),2)
            hud=f"X: {t['x']:.1f}% · Y: {t['y']:.1f}%"
        if c['k']=='C1':
            self._render_blur_live(dragging=True,dragging_clip=c,drag_hud=hud)
            return
    # Coalesced 60 FPS Canvas-only update during Text drag (<0.4ms, ZERO event queue backlog!)
    self._pending_ov_args=(c,hud,snap_x,snap_y)
    if not getattr(self,'_ov_drag_timer',None):
        def _flush_ov():
            self._ov_drag_timer=None
            args=getattr(self,'_pending_ov_args',None)
            if args:
                self._draw_overlays(dragging_clip=args[0],drag_hud=args[1],snap_x=args[2],snap_y=args[3])
        self._ov_drag_timer=self.r.after(12,_flush_ov)
 def _render_play_button(self):
    """Sync Main Circular Smart Play (38px/46px) & Equalizer with PlaybackController."""
    st=self.playback_ctrl.state if hasattr(self,'playback_ctrl') else playback_controller.PlaybackState.EMPTY
    pb=getattr(self,'playbtn',None)
    if pb is not None and pb.winfo_exists() and hasattr(pb,'set_playback_state'):
        pb.set_playback_state(st)
        pb.refresh_progress()
    eq=getattr(self,'eq_widget',None)
    if eq is not None and eq.winfo_exists():
        eq._draw()

 def _on_playback_state_changed(self,new_state,err_msg=''):
    self._render_play_button()
    if new_state==playback_controller.PlaybackState.ERROR and err_msg:
        self.status(f'Lỗi phát: {err_msg[:90]}')
    elif new_state in (playback_controller.PlaybackState.PAUSED,playback_controller.PlaybackState.STOPPED,playback_controller.PlaybackState.ENDED):
        self._update_active_timeline_highlights(self.at,is_playing=False)

 def _update_live_timecode(self,ms):
    try:
        dur_i=int(self.m.get('dur') or 0)
        ms_i=int(ms)
        self.time.config(text=clock(ms_i)+' / '+clock(dur_i))
        if not self.playing:
            pb=getattr(self,'playbtn',None)
            if pb is not None and hasattr(pb,'refresh_progress'):
                pb.refresh_progress()
    except Exception:
        pass

 def _update_active_timeline_highlights(self,t_ms,is_playing=False):
    """Lightweight (<0.3ms) dirty-tag Timeline overlay during playback:
    - Active Subtitle highlight on T1/S2/S1 (without altering manual selection)
    - Waveform Playback Highlight (played portion brighter + active audio clip glow)
    - Mini Stereo VU Meter at A1 track header from real PCM dBFS
    - Smooth Auto-Follow Playhead (ZERO full Timeline redraw!)."""
    tl=getattr(self,'tl',None)
    if tl is None or not tl.winfo_exists():return
    p=self.tm.colors
    tl.delete('play_hl')
    hx=self.ms_to_x(float(t_ms))
    # 1. Active Subtitle Highlight (§03)
    for a,b,y0,y1,c in getattr(self,'_sub_rects',[]):
        if c['a']<=t_ms<=c['b']:
            tl.create_rectangle(a,y0+1,b,y1-2,outline=p['accent'],width=1.6,tags='play_hl')
            break
    # 2. Waveform Playback Highlight & Active Audio Clip Glow (§05, §06)
    rms=float(getattr(self.audio_mixer_engine,'meter_rms',0.0)) if hasattr(self,'audio_mixer_engine') else 0.0
    for a,b,y0,y1,c,k in getattr(self,'_aud_rects',[]):
        if b<=a:continue
        if c['a']<=t_ms<=c['b']:
            px=max(a,min(b,hx))
            # Subtle bright wash on played portion left of Playhead + active glow border
            if px>a+2:
                tl.create_rectangle(a+1,y0,px,y1,fill='',outline='#88FFD0' if k.startswith('A') else '#66C9FA',width=1,tags='play_hl')
            if is_playing:
                glow_w=2.0 if rms>0.04 else 1.2
                tl.create_rectangle(a,y0,b,y1,outline='#88FFD0' if k.startswith('A') else '#66C9FA',width=glow_w,tags='play_hl')
    # 3. Real PCM Mini VU Meter on A1 track header (§07)
    if hasattr(self,'audio_mixer_engine'):
        db_l=float(getattr(self.audio_mixer_engine,'dbfs_l',-60.0))
        db_r=float(getattr(self.audio_mixer_engine,'dbfs_r',-60.0))
        for y0,y1,k in getattr(self,'lanes',[]):
            if k.startswith('A'):
                frac_l=max(0.0,min(1.0,(db_l+60.0)/60.0))
                frac_r=max(0.0,min(1.0,(db_r+60.0)/60.0))
                mw=44
                col_l='#EF4444' if db_l>=-1 else ('#FB923C' if db_l>=-6 else ('#FACC15' if db_l>=-18 else '#52E3B0'))
                col_r='#EF4444' if db_r>=-1 else ('#FB923C' if db_r>=-6 else ('#FACC15' if db_r>=-18 else '#52E3B0'))
                tl.create_rectangle(68,y1-6,68+mw,y1-4,fill=p['input_bg'],outline='',tags='play_hl')
                tl.create_rectangle(68,y1-3,68+mw,y1-1,fill=p['input_bg'],outline='',tags='play_hl')
                if frac_l>0.01:
                    tl.create_rectangle(68,y1-6,68+int(mw*frac_l),y1-4,fill=col_l,outline='',tags='play_hl')
                if frac_r>0.01:
                    tl.create_rectangle(68,y1-3,68+int(mw*frac_r),y1-1,fill=col_r,outline='',tags='play_hl')
    tl.tag_raise('head')
    # 4. Optional Auto-Follow Playhead (default OFF, strictly paused during Zoom or manual scroll, §10)
    if (is_playing and getattr(self,'_auto_follow_playhead',False) and self.m.get('dur')
            and not self.tl_vp.is_zoom_guard_active()
            and not (hasattr(self,'tl_hscroll') and getattr(self.tl_hscroll,'_dragging',False))):
        vw=max(200,tl.winfo_width())
        if hx>vw-36 or hx<120:
            self.tl_vp.jump_to_playhead(t_ms)
            if hasattr(self,'tl_hscroll') and self.tl_hscroll.winfo_exists():
                self.tl_hscroll.set_ratio(self.tl_vp.thumb_ratio())
            self.schedule_draw()

 def _halt_backend_pipeline(self):
    self.epoch+=1
    if hasattr(self,'audio_mixer_engine'):
        try:self.audio_mixer_engine.stop()
        except Exception:pass
    for p in list(self.procs):
        try:
            if p.poll() is None:p.terminate()
        except Exception:pass
    self.procs=[]
    if getattr(self,'timer',None):
        try:self.r.after_cancel(self.timer)
        except Exception:pass
        self.timer=None
    if getattr(self,'_scrub_timer',None):
        try:self.r.after_cancel(self._scrub_timer)
        except Exception:pass
        self._scrub_timer=None

 def _start_playback_pipeline(self,sid,start_ms,rate=1.0):
    self._halt_backend_pipeline()
    self.playing=True
    self._play_rate=rate
    self.timer=self.r.after(4,lambda s=sid:self.decode(fast_seek=False,ctrl_sid=s))

 def _schedule_scrub_frame(self,gen,target_ms):
    if getattr(self,'_scrub_timer',None):
        try:self.r.after_cancel(self._scrub_timer)
        except Exception:pass
    def _go():
        self._scrub_timer=None
        if hasattr(self,'playback_ctrl') and gen!=self.playback_ctrl.seek_gen:return
        self._halt_backend_pipeline()
        self.playing=False
        self.decode(fast_seek=True)
    self._scrub_timer=self.r.after(28,_go)

 def _schedule_single_frame(self,gen,target_ms):
    if getattr(self,'_scrub_timer',None):
        try:self.r.after_cancel(self._scrub_timer)
        except Exception:pass
    def _go():
        self._scrub_timer=None
        if hasattr(self,'playback_ctrl') and gen!=self.playback_ctrl.seek_gen:return
        self._halt_backend_pipeline()
        self.playing=False
        self.decode(fast_seek=False)
    self._scrub_timer=self.r.after(8,_go)

 def stop(self):
    if hasattr(self,'playback_ctrl'):
        self.playback_ctrl.stop()
    else:
        self._halt_backend_pipeline()
        self.playing=False

 def toggle(self):
    if hasattr(self,'playback_ctrl'):
        self.playback_ctrl.toggle_play_pause()
    else:
        if self.playing:self.stop();self.form()
        else:self.refresh(True)

 def refresh(self,play=None,fast_seek=False):
    if getattr(self,'_edit_refresh_timer',None):
        self.r.after_cancel(self._edit_refresh_timer);self._edit_refresh_timer=None
    if not self.m['file']:
        self._halt_backend_pipeline()
        self.playing=False
        if hasattr(self,'playback_ctrl'):self.playback_ctrl.notify_media_loaded(False)
        self._view_img_id=None
        self.view.delete('all');p=self.tm.colors
        vw=max(100,self.view.winfo_width());vh=max(100,self.view.winfo_height())
        cw,ch=self._current_canvas_dims()
        geom=playback_engine.compute_display_rect(vw-24,vh-24,cw,ch,'fit')
        x0=(vw-geom['display_w'])/2;y0=(vh-geom['display_h'])/2
        self.view.create_rectangle(x0,y0,x0+geom['display_w'],y0+geom['display_h'],fill=p['preview_empty_bg'],outline=p['border_secondary'])
        ph_empty=self.brand.horizontal_logo(height=36,max_width=185,alpha=0.22) if hasattr(self,'brand') else None
        if ph_empty is not None:
            self._empty_logo_ref=ph_empty
            self.view.create_image(vw/2,vh/2-28,image=ph_empty,anchor='center')
        self.view.create_text(vw/2,vh/2+14,text='Chưa có video',justify='center',fill=p['text_secondary'],font=('Segoe UI Semibold',-13))
        self.view.create_text(vw/2,vh/2+38,text=f'Kéo thả video hoặc nhấn Nhập Media để bắt đầu ({cw} × {ch})',justify='center',fill=p['text_muted'],font=('Segoe UI',-10))
        return
    if play is True and hasattr(self,'playback_ctrl'):
        self.playback_ctrl.play()
        return
    immediate=(play is True)
    want_play=bool(self.playing) if (play is None and not hasattr(self,'playback_ctrl')) else bool(play)
    self._halt_backend_pipeline()
    self.playing=want_play
    if hasattr(self,'playback_ctrl') and not want_play:
        self.playback_ctrl._set_state(playback_controller.PlaybackState.PAUSED)
    delay_ms=1 if immediate else (8 if fast_seek else 20)
    self.timer=self.r.after(delay_ms,lambda fs=fast_seek:self.decode(fast_seek=fs))

 def decode(self,fast_seek=False,ctrl_sid=None):
    self.timer=None
    if 'V1' in self.m['hidden']:self._view_img_id=None;self.view.delete('all');self.stop();return
    ep=self.epoch;play=self.playing;start=self.at
    # Lightweight video/audio snapshot (skips deepcopy of 1,000+ subtitle clips on Main UI Thread! §13, §16)
    m={k:v for k,v in self.m.items() if k!='clips'}
    m['clips']=[dict(c) for c in self.m.get('clips',[]) if c.get('k') not in TEXT]
    sid=ctrl_sid if ctrl_sid is not None else (self.playback_ctrl.session_id if hasattr(self,'playback_ctrl') else 0)
    rate=float(getattr(self,'_play_rate',1.0) or 1.0) if play else 1.0
    vw=max(16,self.view.winfo_width());vh=max(16,self.view.winfo_height())
    cw,ch=C.canvas_dims(m)
    geom=playback_engine.compute_display_rect(
        vw,vh,cw,ch,
        getattr(self,'view_mode','fit'),
        getattr(self,'view_zoom',1.0),
        getattr(self,'view_pan',(0.0,0.0))[0],
        getattr(self,'view_pan',(0.0,0.0))[1],
    )
    perf_cfg=getattr(self,'perf_cfg',{}) or {}
    q_mode=perf_cfg.get('preview_quality','Auto')
    size=playback_engine.compute_decode_size(
        geom['display_w'],geom['display_h'],cw,ch,
        q_mode,perf_cfg.get('mode','Tự động'),play,
        quality_priority=bool(perf_cfg.get('quality_priority',True)),
    )
    # Bounded 8-frame LRU RAM Cache hit for instant (<1ms) pause/scrub without spawning FFmpeg (§17)
    frame_lru=getattr(self,'_frame_lru',None)
    lru_key=(m.get('file',''),int(round(start/40.0)),int(size[0]),int(size[1]))
    if not play and frame_lru is not None and lru_key in frame_lru:
        c_raw,c_w,c_h=frame_lru[lru_key]
        frame_lru.move_to_end(lru_key)
        self.paint(c_raw,c_w,c_h,start,0.2,0.0)
        return
    play_fps=max(10.0,min(60.0,float(m.get('fps') or 24.0)))
    proxy_mgr=getattr(self,'proxy_mgr',None)
    proxy_src=None if (q_mode=='Full' or not play or proxy_mgr is None) else proxy_mgr.get_proxy(m['file'],perf_cfg.get('proxy_res','720p'))
    hw_accel=getattr(self,'hw_accel',None)
    hw_args,dec_label=hw_accel.select_hwaccel_args(perf_cfg,m.get('w',0),m.get('h',0),m.get('vcodec','')) if hw_accel else ([],'CPU')
    perf_stats=getattr(self,'perf_stats',None)
    if perf_stats is not None:
        perf_stats.reset()
        perf_stats.src_fps=play_fps
        perf_stats.decoder_label=dec_label
        perf_stats.active_quality=q_mode
    use_buf=bool(play and perf_cfg.get('smart_buffer',True))
    buf_cap=max(8,min(36,int(play_fps*0.6))) if use_buf else 2
    if perf_stats is not None:
        perf_stats.buffer_cap=buf_cap
    processes=self.procs
    def current():return ep==self.epoch
    def spawn(args,**kw):
        if not current():raise InterruptedError()
        child=proc(args,**kw)
        processes.append(child)
        if not current():child.terminate()
        return child
    def warn(msg):
        self.q.put(lambda:self.status('Âm thanh xem trước: '+msg) if current() else None)
    start_clock=[]
    gate=threading.Event()
    ended=threading.Event()
    ready=threading.Event()
    def stream_windowed_audio():
        try:
            with tempfile.TemporaryDirectory() as ad:
                blocks=C.audio_blocks(m,ad,start,spawn,lambda:current() and not ended.is_set())
                first=next(blocks,None)
                if not first or not current() or ended.is_set():return
                with tempfile.TemporaryFile() as a_err:
                    with spawn(['ffplay','-v','error','-nodisp','-autoexit','-f','s16le','-ar','48000',
                                '-ch_layout','stereo','-probesize','32','-analyzeduration','1','-i','pipe:0'],
                               stdin=subprocess.PIPE,stderr=a_err) as sound_proc:
                        ready.set()
                        while not gate.wait(.05):
                            if not current() or ended.is_set():return
                        if not current() or ended.is_set():return
                        from itertools import chain
                        # A slow initial mix must not play previously elapsed dialogue.
                        skip=int(max(0.0,time.monotonic()-start_clock[0])*48000)*4 if start_clock else 0
                        for block in chain((first,),blocks):
                            if not current() or ended.is_set():break
                            if skip>=len(block):
                                skip-=len(block)
                                continue
                            try:
                                sound_proc.stdin.write(block[skip:])
                            except BrokenPipeError:
                                break
                            skip=0
                            processes[:]=[child for child in processes if child.poll() is None]
                        try:
                            if sound_proc.stdin:sound_proc.stdin.close()
                        except Exception:
                            pass
                        if current() and not ended.is_set():
                            rc=sound_proc.poll()
                            if rc and rc!=0:
                                a_err.seek(0)
                                msg=a_err.read().decode(errors='replace').strip()[-200:]
                                if msg:warn(msg)
        except Exception as exc:
            if current() and not ended.is_set():warn(str(exc))
        finally:
            ready.set()

    def _emit_frame(raw_data,fw,fh,ft_ms,f_dm,f_drift):
        pf_lock=getattr(self,'_pending_frame_lock',None)
        if pf_lock is not None:
            with pf_lock:
                self._pending_frame=(ep,raw_data,fw,fh,ft_ms,f_dm,f_drift)
        else:
            self.q.put(lambda d_=raw_data,w_=fw,h_=fh,t_=ft_ms:self.paint(d_,w_,h_,t_) if current() else None)

    def work():
        try:
            mx_d=m.get('audio_mixer') or {}
            has_audio=bool(play and (
                any(c['k'].startswith('A') and c.get('vol',100) and c['b']>start and c['k'] not in m.get('hidden',[]) for c in m['clips'])
                or (m.get('audio') and 'V1' not in m.get('hidden',[]) and 'V1_AUDIO' not in m.get('hidden',[]))
                or (mx_d.get('separated') and mx_d.get('bgm_file') and 'A3' not in m.get('hidden',[]))
            ))
            use_rt_mixer=bool(
                has_audio and hasattr(self,'audio_mixer_engine')
                and self.audio_mixer_engine.can_use_for_project(m)
                and abs(float(rate)-1.0)<0.02
            )
            if has_audio and not use_rt_mixer:
                if shutil.which('ffplay'):
                    task(stream_windowed_audio)
                else:
                    warn('Thiếu FFplay');ready.set()
            else:
                ready.set()

            with tempfile.TemporaryDirectory() as d:
                if not current():return
                def run_decode_pass(cur_hw_args):
                    args,g,w,h=C.video(
                        m,d,start,size,play_fps if play else None,
                        hwaccel_args=cur_hw_args,source_override=proxy_src,fast_seek=fast_seek and not play,
                        include_subtitles=False,
                    )
                    frame_bytes=w*h*3
                    with tempfile.TemporaryFile() as err:
                        args+=['-filter_complex',g,'-map','[v]']+([] if play else ['-frames:v','1'])+['-pix_fmt','rgb24','-f','rawvideo','-']
                        with spawn(args,cwd=d,stdout=subprocess.PIPE,stderr=err) as p:
                            if not play:
                                t_d=time.perf_counter()
                                data=p.stdout.read(frame_bytes)
                                dec_ms=(time.perf_counter()-t_d)*1000.0
                                if not current() and p.poll() is None:p.terminate()
                                p.wait()
                                if len(data)==frame_bytes:
                                    if frame_lru is not None:
                                        frame_lru[lru_key]=(data,w,h)
                                        while len(frame_lru)>getattr(self,'_frame_lru_max',8):
                                            frame_lru.popitem(last=False)
                                    _emit_frame(data,w,h,start,dec_ms,0.0)
                                    return 1,''
                                err.seek(0)
                                return 0,err.read().decode(errors='replace')[-250:]

                            # Smart Bounded Frame Buffer: dedicated producer thread reads ahead 0.3-0.6s
                            fq=queue.Queue(maxsize=buf_cap)
                            def producer():
                                idx=0
                                while current():
                                    t_d=time.perf_counter()
                                    raw=p.stdout.read(frame_bytes)
                                    dm=(time.perf_counter()-t_d)*1000.0
                                    if len(raw)!=frame_bytes:break
                                    while current():
                                        try:
                                            fq.put((idx,raw,dm),timeout=0.05)
                                            break
                                        except queue.Full:
                                            continue
                                    idx+=1
                                try:fq.put(None,timeout=0.2)
                                except queue.Full:pass

                            prod_t=threading.Thread(target=producer,daemon=True)
                            prod_t.start()
                            audio=None;n=0;begin=None
                            while current():
                                try:item=fq.get(timeout=0.1)
                                except queue.Empty:
                                    if not prod_t.is_alive():break
                                    continue
                                if item is None:break
                                idx,data,dm=item
                                if perf_stats is not None:
                                    perf_stats.buffer_len=fq.qsize()
                                if begin is None:
                                    ready.wait(.2)
                                    if not current():break
                                    begin=time.monotonic()
                                    start_clock.append(begin)
                                    gate.set()
                                    if use_rt_mixer:
                                        try:
                                            self.audio_mixer_engine.load_session_stems(m,dub_wav_path='',start_ms=start)
                                            self.audio_mixer_engine.start(start)
                                        except Exception:
                                            if shutil.which('ffplay'):
                                                audio=spawn(['ffplay','-v','error','-nodisp','-autoexit','-ss',str(start/1000),m['file']],stderr=subprocess.DEVNULL)
                                    if hasattr(self,'playback_ctrl'):
                                        self.playback_ctrl.clock.start(start,rate=rate)
                                frame_pts_ms=start+(idx*1000.0/play_fps)
                                clock_ms=self.playback_ctrl.clock.now_ms() if hasattr(self,'playback_ctrl') else (start+(time.monotonic()-begin)*1000.0*rate)
                                wait_s=(frame_pts_ms-clock_ms)/(1000.0*max(0.25,rate))
                                if wait_s>0.002:
                                    time.sleep(min(0.12,wait_s))
                                    clock_ms=self.playback_ctrl.clock.now_ms() if hasattr(self,'playback_ctrl') else (start+(time.monotonic()-begin)*1000.0*rate)
                                drift_ms=clock_ms-frame_pts_ms
                                # Drop expired preview frames cleanly (>1.5 frame late) to keep audio locked (§11)
                                if drift_ms>(1500.0/play_fps) and n>0 and not fq.empty():
                                    if perf_stats is not None:
                                        perf_stats.record_drop(1)
                                    continue
                                t_ms=min(m['dur']-1,int(round(frame_pts_ms)))
                                _emit_frame(data,w,h,t_ms,dm,drift_ms)
                                n+=1
                            if not current() and p.poll() is None:p.terminate()
                            p.wait()
                            if audio:
                                if audio.poll() is None:audio.terminate()
                                audio.wait()
                            if n==0:
                                err.seek(0)
                                return 0,err.read().decode(errors='replace')[-250:]
                            return n,''

                n_frames,err_txt=run_decode_pass(hw_args)
                # Automatic GPU -> CPU safe fallback if hardware decoder failed
                if n_frames==0 and hw_args and current():
                    if hw_accel is not None:
                        hw_accel.mark_failed(hw_args[-1],err_txt)
                    if perf_stats is not None:
                        perf_stats.decoder_label='CPU (Fallback)'
                    n_frames,err_txt=run_decode_pass([])
                if current() and n_frames==0:
                    raise ValueError(err_txt or 'Không có frame tại mốc này')
                if play and current():
                    if hasattr(self,'playback_ctrl'):
                        self.q.put(lambda s=sid:self.end(ep,'',ctrl_sid=s))
                    else:
                        self.q.put(lambda:self.end(ep))
        except Exception as exc:
            if hasattr(self,'playback_ctrl'):
                self.q.put(lambda s=str(exc),cs=sid:self.end(ep,s,ctrl_sid=cs))
            else:
                self.q.put(lambda s=str(exc):self.end(ep,s))
        finally:
            ended.set()
            gate.set()
    task(work)
 def only_translation(self):
    """Switch subtitle display to S2 translation only (hides S1 cleanly without deleting S1 data)."""
    if not any((c.get('text') or '').strip() for c in subtitles(self.m,'S2')):
        return self.status('Chưa có bản dịch S2. Giữ nguyên phụ đề gốc.')
    if 'S1' not in self.m.get('hidden',[]) or 'S2' in self.m.get('hidden',[]):
        self.mark()
        C.show_translation(self.m)
        if hasattr(self,'commit_ai_batch'):
            self.commit_ai_batch(tracks_changed=['S1','S2'],preserve_playhead=True,keep_player_running=True)
        else:
            self.update()
    self.status('Đang hiện bản dịch S2 • S1 vẫn được giữ trên Timeline')
 def request_preview_update(self,clip_obj=None):
    """Decoupled overlay-only preview refresh (ZERO FFmpeg decoder restart, §03)."""
    if hasattr(self,'_render_subtitle_overlay_live'):
        self._render_subtitle_overlay_live(dragging_clip=clip_obj)
    else:
        self._draw_overlays(dragging_clip=clip_obj)

 def update_text_overlay(self,clip_obj=None):
    return self.request_preview_update(clip_obj)

 def update_subtitle_overlay(self,clip_obj=None):
    return self.request_preview_update(clip_obj)

 def invalidate_effect_cache(self):
    try:
        subtitle_renderer.clear_cache()
    except Exception:
        pass

 def notify(self,kind,title,body,action=None):
    if hasattr(self,'bell'):
        try:self.bell.post(kind,title,body,action)
        except Exception:pass
 def end(self,ep,s='',ctrl_sid=None):
    if ep==self.epoch:
        if hasattr(self,'playback_ctrl') and ctrl_sid is not None:
            if s:self.playback_ctrl.mark_error(ctrl_sid,s)
            else:self.playback_ctrl.mark_ended(ctrl_sid)
        else:
            self.stop()
        self.form()
        if s:self.status(s);self.notify('Lỗi','Phát video',notices.explain(s))
        else:self.head()
 def set_blur_before_only(self,flag):
    self._blur_before_only=bool(flag)
    self._render_blur_live(dragging=False)

 def set_blur_split_compare(self,flag):
    self._blur_split_compare=bool(flag)
    self._render_blur_live(dragging=False)

 def _apply_live_blur_bytes(self,data,dec_w,dec_h,t,dragging=False):
    c1s=[c for c in self.m['clips'] if c.get('k')=='C1' and 'C1' not in self.m.get('hidden',[])]
    if not c1s or self._blur_before_only or not data:
        return data
    try:
        import numpy as np
        arr=np.frombuffer(data,dtype=np.uint8).reshape((dec_h,dec_w,3))
        pq=c1s[0].get('preview_quality','Auto')
        out=blur_engine.apply_blur_clips_to_rgb(
            arr,c1s,t,dragging=dragging,preview_quality=pq,
            before_only=self._blur_before_only,split_compare=self._blur_split_compare,
        )
        return out.tobytes()
    except Exception:
        return data

 def _render_blur_live(self,dragging=False,dragging_clip=None,drag_hud=''):
    """Ultra-fast (<2ms) Display-Space ROI Blur Preview with 60 FPS coalescing (ZERO 4K copy, ZERO resize, ZERO FFmpeg restart!)."""
    self._blur_live_pending=(dragging,dragging_clip,drag_hud)
    if dragging:
        if getattr(self,'_blur_live_timer',None):
            return
        self._blur_live_timer=self.r.after(16,self._flush_blur_live)
        return
    if getattr(self,'_blur_live_timer',None):
        try:self.r.after_cancel(self._blur_live_timer)
        except Exception:pass
        self._blur_live_timer=None
    self._flush_blur_live()

 def _render_color_live(self,dragging=False,override_grade=None):
    """Instant (<4ms) Display-Space Realtime Color Grading Preview with 60 FPS coalescing (ZERO FFmpeg restart!)."""
    self._color_override=override_grade
    self._render_blur_live(dragging=dragging)

 def _flush_blur_live(self):
    self._blur_live_timer=None
    dragging,dragging_clip,drag_hud=getattr(self,'_blur_live_pending',(False,None,''))
    c1s=[c for c in self.m['clips'] if c.get('k')=='C1' and 'C1' not in self.m.get('hidden',[])]
    disp_rgb=getattr(self,'_cached_disp_rgb',None)
    if disp_rgb is not None and self.W>0 and self.H>0 and disp_rgb.shape[1]==self.W and disp_rgb.shape[0]==self.H:
        out=disp_rgb
        # 1. Apply Realtime Color Grading (LUT + Basic + Light + HSL + Curves + FX) BEFORE Blur/Subtitles!
        cg=getattr(self,'_color_override',None) or self.m.get('color_grade')
        if cg and not color_engine.is_neutral_grade(cg):
            out=color_engine.apply_color_grade_to_rgb(
                out,cg,t_ms=self.at,dragging=dragging,
                before_only=getattr(self,'_color_before_only',False),
                split_compare=getattr(self,'_color_split_compare',False),
            )
        # 2. Apply Smart Blur ROI
        if c1s and not self._blur_before_only:
            pq=c1s[0].get('preview_quality','Auto')
            out=blur_engine.apply_blur_clips_to_rgb(
                out,c1s,self.at,ref_min_dim=float(min(self.W,self.H)),
                dragging=dragging,preview_quality=pq,
                before_only=self._blur_before_only,split_compare=self._blur_split_compare,
            )
        if _PILImage is not None and _PILImageTk is not None:
            self.pic=_PILImageTk.PhotoImage(_PILImage.fromarray(out))
            if self._view_img_id:
                try:self.view.itemconfigure(self._view_img_id,image=self.pic)
                except tk.TclError:pass
    else:
        lf=getattr(self,'_last_frame',None)
        if lf is not None:
            data,dec_w,dec_h,t=lf
            comp_bytes=self._apply_live_blur_bytes(data,dec_w,dec_h,self.at,dragging=dragging)
            if self.W>0 and self.H>0:
                self.pic=render_photo(comp_bytes,dec_w,dec_h,self.W,self.H,high_quality=not dragging)
                if self._view_img_id:
                    try:self.view.itemconfigure(self._view_img_id,image=self.pic)
                    except tk.TclError:pass
    self._draw_overlays(dragging_clip=dragging_clip,drag_hud=drag_hud)

 def paint(self,data,dec_w,dec_h,t,dec_ms=0.0,drift_ms=0.0):
    t_r=time.perf_counter()
    self._last_frame=(data,dec_w,dec_h,t)
    v=self.view
    vw=max(16,v.winfo_width());vh=max(16,v.winfo_height())
    cw,ch=self._current_canvas_dims()
    geom=playback_engine.compute_display_rect(vw,vh,cw,ch,self.view_mode,self.view_zoom,self.view_pan[0],self.view_pan[1])
    w=geom['display_w'];h=geom['display_h']
    x=geom['offset_x'];y=geom['offset_y']
    self.at=t;self.W=w;self.H=h;self.OX=x;self.OY=y
    self.last_decode_size=(dec_w,dec_h)
    # Fast path: skip NumPy conversion completely when no Color Grade & no Blur clips are active (§16, §17)
    try:
        if _PILImage is not None and w>0 and h>0:
            clean_img=_PILImage.frombytes('RGB',(dec_w,dec_h),data)
            if dec_w!=w or dec_h!=h:
                clean_img=clean_img.resize((max(2,int(w)),max(2,int(h))),_PILImage.BICUBIC if self.playing else _PILImage.LANCZOS)
            cg=getattr(self,'_color_override',None) or self.m.get('color_grade')
            has_color=bool(cg and not color_engine.is_neutral_grade(cg))
            c1s=[c for c in self.m['clips'] if c.get('k')=='C1' and 'C1' not in self.m.get('hidden',[])]
            has_blur=bool(c1s and not self._blur_before_only)
            if has_color or has_blur:
                import numpy as _np
                self._cached_disp_rgb=_np.asarray(clean_img)
                out_rgb=self._cached_disp_rgb
                if has_color:
                    out_rgb=color_engine.apply_color_grade_to_rgb(
                        out_rgb,cg,t_ms=t,dragging=self.playing,
                        before_only=getattr(self,'_color_before_only',False),
                        split_compare=getattr(self,'_color_split_compare',False),
                    )
                if has_blur:
                    pq=c1s[0].get('preview_quality','Auto')
                    out_rgb=blur_engine.apply_blur_clips_to_rgb(
                        out_rgb,c1s,t,ref_min_dim=float(min(w,h)),
                        dragging=self.playing,preview_quality=pq,
                        before_only=self._blur_before_only,split_compare=self._blur_split_compare,
                    )
                self.pic=_PILImageTk.PhotoImage(_PILImage.fromarray(out_rgb)) if out_rgb is not self._cached_disp_rgb else _PILImageTk.PhotoImage(clean_img)
            else:
                self._cached_disp_rgb=None
                self.pic=_PILImageTk.PhotoImage(clean_img)
        else:
            disp_data=self._apply_live_blur_bytes(data,dec_w,dec_h,t,dragging=self.playing)
            self.pic=render_photo(disp_data,dec_w,dec_h,w,h,high_quality=not self.playing)
    except Exception:
        disp_data=self._apply_live_blur_bytes(data,dec_w,dec_h,t,dragging=self.playing)
        self.pic=render_photo(disp_data,dec_w,dec_h,w,h,high_quality=not self.playing)
    if self._view_img_id:
        try:
            v.coords(self._view_img_id,x,y)
            v.itemconfigure(self._view_img_id,image=self.pic)
            v.delete('ov')
        except tk.TclError:
            self._view_img_id=None
    if not self._view_img_id:
        v.delete('all')
        self._view_img_id=v.create_image(x,y,anchor='nw',image=self.pic)
    self._draw_overlays()
    ren_ms=(time.perf_counter()-t_r)*1000.0
    self.perf_stats.record_frame(dec_ms,ren_ms,drift_ms)
    if self.perf_cfg.get('show_player_hud',False):
        self._draw_hud(v)
    else:
        v.delete('perf_hud')
    self.head()
    self._update_live_timecode(t)
    self._update_active_timeline_highlights(t,is_playing=self.playing)
    now=time.monotonic()
    if not self.playing or (now-self._last_ui_sync)>=0.065:
        self._last_ui_sync=now
        self.time.config(text=clock(t)+' / '+clock(self.m['dur']))
        if self.playing:
            self.sync=True
            for k,var in self.fields.items():
                c=self._active_cue(k,t)
                var.set(c['text'] if c else '')
            self.sync=False

 def _draw_hud(self,v):
    if not self.perf_cfg.get('show_player_hud',False):
        v.delete('perf_hud')
        return
    now=time.monotonic()
    if now-self._last_gpu_poll>2.0:
        self._last_gpu_poll=now
        task(self.hw_accel.poll_gpu_metrics)
    st=self.perf_stats;hw=self.hw_accel
    ram=playback_engine.get_system_ram_info()
    ram_s=f'{ram[0]:.1f}/{ram[1]:.1f} GB ({ram[2]}%)' if ram else 'N/A'
    gpu_s=f'{hw.gpu_util_pct}% · {hw.vram_used_mb}/{hw.vram_total_mb} MiB' if hw.has_nvidia and hw.gpu_util_pct is not None else 'N/A'
    lines=[
        f"FPS: {st.real_fps:.1f} / {st.src_fps:.1f}  |  Drop: {st.dropped_frames} ({st.drop_pct:.1f}%)",
        f"Dec: {st.avg_decode_ms:.1f}ms  |  Ren: {st.avg_render_ms:.1f}ms  |  A/V: {st.av_drift_ms:+.1f}ms",
        f"Decoder: {st.decoder_label}  |  Buf: {st.buffer_len}/{st.buffer_cap}",
        f"Preview: {st.active_quality}  |  Proxy: {self.proxy_mgr.status_text}",
        f"RAM: {ram_s}  |  GPU: {gpu_s}",
    ]
    v.delete('perf_hud')
    v.create_rectangle(8,8,350,96,fill='#141414',outline=self.tm.get('accent'),width=1,tags='perf_hud')
    v.create_text(16,14,text='\n'.join(lines),anchor='nw',fill='#E2CCA9',font=('Consolas',-10),tags='perf_hud')
 def photo(self):
    if not self.m['file']:return
    p=fd.asksaveasfilename(defaultextension='.png')
    if not p:return
    m_snap=deepcopy(self.m);at_snap=self.at
    self.status('Đang chụp khung hình…')
    def work():
        with tempfile.TemporaryDirectory() as d:
            args,g,*_=C.video(m_snap,d,at_snap)
            L.run(args+['-filter_complex',g,'-map','[v]','-frames:v','1','-n',p],d)
    self.job(work,lambda _:self.status('Đã lưu ảnh khung hình: '+Path(p).name))
 def export(self):
    if not self.m['file']:return self.status('Chọn video trước')
    if getattr(self,'export_win',None) and self.export_win.winfo_exists():
        self.export_win.deiconify();self.export_win.lift();return
    if hasattr(self,'ai_recovery') and self.ai_recovery is not None:
        try:
            pre_errs=self.ai_recovery.validator.validate_pre_export(self.m)
            n_fail=sum(1 for r in pre_errs if r.status=='FAILED')
            if n_fail>0:
                if mb.askyesno('Kiểm tra trước khi xuất video',
                               f'Phát hiện {n_fail} câu lỗi AI chưa được khắc phục (dịch thiếu hoặc thiếu/hỏng file lồng tiếng).\n\nMở bảng Kiểm tra & Khôi phục AI trước khi xuất?',
                               parent=self.r):
                    self.ai_recovery.audit_after_task('export',len(pre_errs),open_dialog=True)
                    return
        except Exception:
            pass
    self.export_win=export_dialog.SmartExportDialog(self)
 def problems(self):
    msgs=[];m=self.m;aud=subtitles(m,'A1')
    for k in ('S1','S2','A1'):
        prev=None
        for c in subtitles(m,k):
            def issue(s):msgs.append((c,k+'  '+E.stamp(c['a'])+'   '+s))
            if c['b']>m['dur'] or c['b']<=c['a']:issue('Sai thời gian')
            if prev and prev['b']>c['a']:issue('Trùng thời gian')
            if k=='S1' and not any(x['pair']==c['pair'] for x in subtitles(m,'S2')):issue('Thiếu bản dịch')
            if k=='S2':
                if C.bad(c['text']) or C.dialogue.invalid(c['text'],''):issue('Kiểm tra nội dung')
                a=next((a for a in aud if a['pair']==c['pair']),None)
                if not a:issue('Chưa có giọng')
                elif abs(a['a']-c['a'])>80 or abs(a['b']-c['b'])>120:issue('Kiểm tra nhịp đọc')
            if c.get('obsolete'):issue('Lời đọc đã thay đổi')
            prev=c
    return msgs
 def errors(self):
    p,f=pop(self.r,'Kiểm tra • Chọn câu để sửa')
    issues=self.problems()
    lst=tk.Listbox(f,width=52,height=12,bg=self.tm.get('input_bg'),fg=self.tm.get('text_primary'),selectbackground=self.tm.get('accent'),selectforeground=self.tm.get('active_button_text'),bd=0,highlightthickness=1,highlightbackground=self.tm.get('input_border'))
    self.tm.register(lst,bg='input_bg',fg='text_primary',selectbackground='accent',selectforeground='active_button_text',highlightbackground='input_border')
    lst.pack(fill='both',expand=True)
    for c,s in issues:lst.insert('end',s)
    if not issues:lst.insert('end','Không phát hiện lỗi theo quy tắc tại máy')
    def jump(action=None):
        if not issues or not lst.curselection():return
        c=issues[lst.curselection()[0]][0];p.destroy();self.choose(c,True)
        if action:self.dialog(action)
    btn(f,'Đến câu',jump);btn(f,'Dịch lại',lambda:jump('Dịch'));btn(f,'Tạo giọng',lambda:jump('Lồng tiếng'));btn(f,'Đóng',p.destroy)
 def dialog(self,op,ocr=False):
    if op=='Lồng tiếng':
        return voice_studio.open_voice_studio(self,self.current())
    if not self.m['file']:return self.status('Mở video trước')
    if op=='Sửa lỗi':return self.errors()
    if self.busy:return self.status('Một tác vụ đang chạy')
    asr=op=='Tách phụ đề';tts=op=='Lồng tiếng';review=op=='Kiểm duyệt'
    p,f=pop(self.r,op+' thủ công')
    out='S1' if asr else 'A1' if tts else 'S2'
    src='S2' if tts else 'S1'
    def param(s,initial,choices=None,free=False):
        row=box(f);label(row,s,DIM,width=16);v=value(initial)
        if choices:combo(row,v,choices,33,free)
        else:entry(row,v,35)
        return v
    if not asr:
        scope=param('Phạm vi','Đang chọn' if self.ids else 'Toàn bộ',['Toàn bộ','Đang chọn','Chỉ còn thiếu'])
        label(box(f),src+'   →   '+out+'     •     Ctrl + nhấn để chọn nhiều câu',BLUE)
    if tts:
        engine=param('Kênh TTS','piper',list(C.channels.VOICES))
        voice=param('Giọng',C.channels.VOICES['piper'][0],sum(C.channels.VOICES.values(),[]))
        engine.trace_add('write',lambda *_:voice.set(C.channels.VOICES[engine.get()][0]))
        label(box(f),'Cài kênh đã chọn bằng Cai_TTS.cmd trước khi chạy.',DIM)
    elif asr:
        engine=param('Phương pháp','OCR · Tesseract' if ocr else 'Phụ đề nhúng',['Phụ đề nhúng','Whisper · Trung','OCR · Tesseract'])
        model=param('Model / mã OCR','chi_sim')
        btn(f,'Chọn thư mục faster-whisper',lambda:model.set(fd.askdirectory(parent=p)),False,'top')
    else:
        provider=param('Nhà cung cấp',self.defaults.get('provider','Gemini'),['Gemini','OpenAI'])
        model=param('ID model',self.defaults.get(provider.get(),''),['gemini-2.5-flash','gemini-2.5-pro','gpt-4.1','gpt-4o-mini'],True)
        key=param('API key','');f.winfo_children()[-1].winfo_children()[-1].configure(show='•')
        def switch(*_):
            n=provider.get();key.set(self.keys.get(n,os.getenv(n.upper()+'_API_KEY','')));model.set(self.defaults.get(n,''))
        provider.trace_add('write',switch);switch()
        prompt=param('Prompt bổ sung',self.m['context'])
        label(box(f),'Gửi lời thoại và ngữ cảnh đến API đã chọn • có thể tính phí',DIM)
    note=label(box(f),'Chưa bắt đầu',GREEN,wraplength=430,justify='left')
    bar=ttk.Progressbar(f);bar.pack(fill='x',pady=8)
    foot=box(f);running=[False];cancel=threading.Event()
    def close():
        if running[0]:cancel.set();note.config(text='Chờ tác vụ hiện tại kết thúc, bỏ kết quả…')
        else:p.destroy()
    p.protocol('WM_DELETE_WINDOW',close)
    btn(foot,'Đóng / Hủy',close)
    def finish(s):
        self.busy=running[0]=False;bar.stop();bar.configure(mode='determinate',value=100 if s.startswith('Hoàn tất') else 0);go.config(state='normal');note.config(text=s);self.status(s)
    def start():
        if self.busy:return
        if out in self.m['locked']:return note.config(text='Mở khóa '+out+' trước')
        m=deepcopy(self.m);model_id='' if tts else model.get().strip()
        dest={c['pair']:c for c in subtitles(m,out)}
        targets=[]
        if not asr:
            pairs={c['pair'] for c in m['clips'] if c['id'] in self.ids and c['pair']}
            targets=[c for c in subtitles(m,src) if scope.get()!='Đang chọn' or c['id'] in self.ids or c['pair'] in pairs]
            if scope.get()=='Chỉ còn thiếu':targets=[c for c in targets if c['pair'] not in dest or dest[c['pair']].get('obsolete') or C.bad(dest[c['pair']]['text'])]
            if not targets:return note.config(text='Không có câu phù hợp. Kiểm tra track và phạm vi.')
        if tts:
            name=engine.get();v=voice.get()
            if v not in C.channels.VOICES[name]:return note.config(text='Chọn giọng đúng kênh')
        elif asr:name=engine.get()
        else:
            name=provider.get();token=key.get().strip();context=prompt.get()
            if not model_id or not token:return note.config(text='Nhập ID model và API key')
            self.save_api_credentials(name,token,model_id)
        self.busy=running[0]=True;cancel.clear();go.config(state='disabled');bar.configure(mode='indeterminate');bar.start()
        begin=time.monotonic();note.config(text='Đang xử lý…')
        def log(s):self.q.put(lambda:note.config(text=s) if running[0] else None)
        def job():
            if asr:
                if name=='Phụ đề nhúng':
                    data=E.parse(L.run(C.base()+['-i',m['file'],'-map','0:s:0','-f','srt','-']).decode('utf8'))
                elif name.startswith('Whisper'):
                    import scan
                    data=dict(rows=scan.listen(m['file'],model_id))
                else:data=dict(rows=C.ocr(m,model_id,cancel,log))
                return C.rows(data),''
            if tts:return C.tts(targets,name,v,Path.home()/'DMStudioAudio'/C.uid(),log),''
            result=[];scene=subtitles(m,'S1');error=''
            for pos in range(0,len(targets),16):
                if cancel.is_set():break
                batch=targets[pos:pos+16];ids=[c['id'] for c in batch]
                selected={i for i,c in enumerate(scene) if c['id'] in ids}
                payload=dict(context=context,targets=ids,scene=[dict(id=c['id'],source=c['text'],speaker=c['role'],ms=c['b']-c['a'],previous=dest.get(c['pair'],{}).get('text','')) for i,c in enumerate(scene) if any(abs(i-n)<=4 for n in selected)])
                log(f'Đang xử lý {pos+1}–{pos+len(batch)} / {len(targets)}')
                try:
                    reply=C.ask(name,model_id,token,E.SYSTEM+C.dialogue.RULES+' Giữ nguyên ID chuỗi.'+(' Biên tập lại previous, sửa thiếu ý, xưng hô, phủ định, số liệu.' if review else ''),payload)
                    valid=C.collect(reply,ids)
                except Exception as exc:error=str(exc);break
                for c in batch:
                    if c['id'] not in valid:continue
                    text,dub=valid[c['id']]
                    old=dest.get(c['pair'])
                    item=deepcopy(old) if old else clip('S2',c['a'],c['b'],role=c['role'],pair=c['pair'])
                    item.update(text=text,dub=dub,manual=False);result.append(item)
            return result,error
        def done(data):
            result,error=data
            if cancel.is_set():return finish('Đã hủy • không ghi kết quả')
            if self.m['file']!=m['file'] or out in self.m['locked']:return finish('Phiên đã đổi hoặc track bị khóa')
            self.mark();n=0
            for c in result:
                old=dest.get(c['pair']);now=next((a for a in subtitles(self.m,out) if a['pair']==c['pair']),None)
                origin=next((x for x in targets if x['pair']==c['pair']),None)
                if now!=old or (origin and self.current(origin['id'])!=origin):continue
                if review or (old and old.get('manual')):
                    if not mb.askyesno('Duyệt thay đổi',f"Hiện tại\n{(old or {}).get('text','')}\n\nĐề xuất\n{c['text']}\n\nChấp nhận?",parent=p):continue
                if now:self.m['clips'].remove(now)
                if out=='S2' and old and (old['dub'] or old['text'])!=c['dub']:
                    for a in subtitles(self.m,'A1'):
                        if a['pair']==c['pair']:a['obsolete']=True
                self.m['clips'].append(c);n+=1
                if tts:self.peaks(c['file'])
            total=len(result) if asr else len(targets)
            self.update();finish(('Hoàn tất' if n and n==total else 'Cần kiểm tra')+f' • {out}   {n}/{total}   • {time.monotonic()-begin:.1f}s\n'+error)
        self.job(job,done,finish)
    go=btn(foot,'Bắt đầu '+op.lower(),start,True,'right')
def ppm(raw,w,h):
    return tk.PhotoImage(data=f'P6\n{w} {h}\n255\n'.encode()+raw,format='ppm')

def render_photo(raw,dec_w,dec_h,disp_w,disp_h,high_quality=True):
    """Convert decoded RGB24 frame (dec_w x dec_h) into Tk PhotoImage at exact (disp_w x disp_h).
    Uses Lanczos when paused and Bicubic during playback for crisp, artifact-free display."""
    if _PILImage is not None and _PILImageTk is not None:
        img=_PILImage.frombytes('RGB',(dec_w,dec_h),raw)
        if dec_w!=disp_w or dec_h!=disp_h:
            filt=_PILImage.LANCZOS if high_quality else _PILImage.BICUBIC
            img=img.resize((max(2,int(disp_w)),max(2,int(disp_h))),filt)
        return _PILImageTk.PhotoImage(img)
    return ppm(raw,dec_w,dec_h)
