# SPDX-License-Identifier: Apache-2.0
"""Transient notification banners, PipeWire alerts and DND policy."""
from __future__ import annotations
import os, re, shutil, signal, subprocess, sys, time
from dataclasses import dataclass
from pathlib import Path

@dataclass
class AlertNotification:
    id:int; app_name:str; app_icon:str; summary:str; body:str; actions:list
    urgency:int; expire_timeout:int; sound_name:str=""; app_key:str=""; suppress_sound:bool=False

class NotificationAlertPolicy:
    def __init__(self, settings): self.settings=settings
    def decide(self,n):
        critical=n.urgency>=2
        if self.settings.do_not_disturb and not (critical and self.settings.critical_bypass_dnd):
            return False,False
        prefs=self.settings.app_notification_prefs(n.app_key)
        return bool(prefs.get("banner",True)),bool(self.settings.notification_sounds and
            prefs.get("sound",True) and not n.suppress_sound and n.urgency>=1)

class AlertAudio:
    """Play packaged notification sounds without changing system volume."""
    def __init__(self,sound_dir="/usr/share/sounds/freedesktop/stereo",player="pw-play",
                 min_interval=0.5,max_concurrent=2,clock=time.monotonic):
        self.sound_dir=Path(sound_dir).resolve(); self.player=player; self.processes={}; self.closed=False
        self.min_interval=max(0.0,float(min_interval)); self.max_concurrent=max(1,int(max_concurrent))
        self.clock=clock; self.last_play=None
    def resolve(self,n):
        name=n.sound_name or ("dialog-warning" if n.urgency>=2 else "message")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",name): return None
        for ext in (".oga",".ogg",".wav",".flac"):
            candidate=(self.sound_dir/(name+ext)).resolve()
            if candidate.is_relative_to(self.sound_dir) and candidate.is_file() and os.access(candidate,os.R_OK):
                return str(candidate)
        return None
    def play(self,n):
        if self.closed: return False
        now=self.clock()
        if self.last_play is not None and now-self.last_play < self.min_interval: return False
        sound=self.resolve(n)
        if sound is None or shutil.which(self.player) is None: return False
        self.reap()
        if len(self.processes)>=self.max_concurrent: return False
        command=[self.player,"--media-role=Notification","--volume=0.70",sound]
        if shutil.which("setpriv"):
            command=["setpriv","--pdeathsig","TERM","--",*command]
        try:
            p=subprocess.Popen(command,stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True,close_fds=True)
        except OSError as exc:
            print(f"Light OS notification audio unavailable: {exc}",file=sys.stderr); return False
        self.processes[p.pid]=p; self.last_play=now; return True
    def reap(self):
        for pid,p in list(self.processes.items()):
            if p.poll() is not None: self.processes.pop(pid,None)
    def stop_all(self):
        for pid,p in list(self.processes.items()):
            if p.poll() is None:
                try: os.killpg(pid,signal.SIGTERM)
                except (ProcessLookupError,PermissionError): pass
        for p in list(self.processes.values()):
            try: p.wait(timeout=.5)
            except subprocess.TimeoutExpired:
                try: os.killpg(p.pid,signal.SIGKILL)
                except (ProcessLookupError,PermissionError): pass
                p.wait()
        self.processes.clear()
    def shutdown(self): self.closed=True; self.stop_all()

class _BannerStack:
    def __init__(self,application,layer_shell,service,settings):
        import gi
        gi.require_version("Gtk","4.0")
        from gi.repository import Gtk,GLib
        self.Gtk,self.GLib=Gtk,GLib; self.service=service; self.settings=settings
        self.visible={}; self.queue=[]; self.timers={}
        self.window=Gtk.ApplicationWindow(application=application)
        self.window.set_title("Light OS notifications"); self.window.add_css_class("light-notifications")
        layer_shell.init_for_window(self.window); layer_shell.set_namespace(self.window,"light-os-notifications")
        layer_shell.set_layer(self.window,layer_shell.Layer.OVERLAY)
        layer_shell.set_keyboard_mode(self.window,layer_shell.KeyboardMode.NONE)
        for edge in (layer_shell.Edge.TOP,layer_shell.Edge.RIGHT):
            layer_shell.set_anchor(self.window,edge,True); layer_shell.set_margin(self.window,edge,16)
        self.stack=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=10)
        self.stack.set_size_request(360,-1); self.window.set_child(self.stack); self.window.set_visible(False)
    def _timeout(self,n):
        if n.expire_timeout==0 or n.urgency>=2: return 0
        return min(n.expire_timeout,120000) if n.expire_timeout>0 else self.settings.banner_timeout_ms
    def _cancel(self,nid):
        source=self.timers.pop(nid,None)
        if source is not None: self.GLib.source_remove(source)
    def _arm(self,n):
        self._cancel(n.id); ms=self._timeout(n)
        if ms>0: self.timers[n.id]=self.GLib.timeout_add(ms,self._expire,n.id)
    def _widget(self,n):
        Gtk=self.Gtk; card=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=6)
        card.add_css_class("notification-banner")
        header=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
        app=Gtk.Label(label=n.app_name or "Notification"); app.set_xalign(0); app.set_hexpand(True)
        app.add_css_class("muted-label"); header.append(app)
        close=Gtk.Button(label="×"); close.add_css_class("panel-button")
        close.connect("clicked",lambda *_:self.dismiss(n.id)); header.append(close); card.append(header)
        title=Gtk.Label(label=n.summary); title.set_xalign(0); title.set_wrap(True)
        title.add_css_class("banner-title"); card.append(title)
        if n.body:
            body=Gtk.Label(label=n.body); body.set_xalign(0); body.set_wrap(True)
            body.add_css_class("banner-body"); card.append(body)
        actions=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=6)
        for key,label in n.actions:
            if key=="default": continue
            button=Gtk.Button(label=label); button.add_css_class("panel-button")
            button.connect("clicked",lambda _b,nid=n.id,k=key:self.action(nid,k)); actions.append(button)
        if actions.get_first_child() is not None: card.append(actions)
        click=Gtk.GestureClick(); click.connect("released",lambda *_:self.activate(n.id)); card.add_controller(click)
        return card
    def _render(self):
        child=self.stack.get_first_child()
        while child is not None:
            nxt=child.get_next_sibling(); self.stack.remove(child); child=nxt
        for n in self.visible.values(): self.stack.append(self._widget(n))
        self.window.set_visible(bool(self.visible))
    def _show(self,n):
        self.visible[n.id]=n; self._render(); self._arm(n)
    def show(self,n):
        if n.id in self.visible:
            self.visible[n.id]=n; self._render(); self._arm(n); return
        self.queue=[q for q in self.queue if q.id!=n.id]
        if len(self.visible)>=3 and n.urgency>=2:
            old=next((nid for nid,item in self.visible.items() if item.urgency<2),None)
            if old is not None: self.remove(old,False,4)
        if len(self.visible)<3: self._show(n)
        elif len(self.queue)<20:
            self.queue.append(n)
        elif n.urgency>=2:
            replace_at=next((i for i,item in enumerate(self.queue) if item.urgency<2),None)
            if replace_at is not None:
                self.queue.pop(replace_at)
                self.queue.append(n)
    def _fill(self):
        while self.queue and len(self.visible)<3: self._show(self.queue.pop(0))
    def remove(self,nid,notify=False,reason=2):
        self.queue=[q for q in self.queue if q.id!=nid]
        existed=self.visible.pop(nid,None) is not None; self._cancel(nid)
        if existed:
            self._render()
            if notify: self.service.banner_closed(nid,reason)
            self._fill()
        return existed
    def _expire(self,nid):
        self.timers.pop(nid,None); self.remove(nid,True,1); return self.GLib.SOURCE_REMOVE
    def dismiss(self,nid): self.remove(nid,True,2)
    def action(self,nid,key):
        if self.service.invoke_action(nid,key): self.remove(nid,True,2)
    def activate(self,nid):
        record=self.service.center.records.get(nid)
        if record:
            flat=record.get("actions",[])
            if any(flat[i]=="default" for i in range(0,len(flat)-1,2)):
                self.service.invoke_action(nid,"default")
        self.remove(nid,True,2)
    def drop_for_dnd(self,keep_critical):
        for nid,item in list(self.visible.items()):
            if not (keep_critical and item.urgency>=2): self.remove(nid,True,4)
        self.queue=[item for item in self.queue if keep_critical and item.urgency>=2]
        self._fill()
    def refresh_timeouts(self):
        for notification in self.visible.values():
            self._arm(notification)

    def close_all(self):
        for nid in list(self.visible): self.remove(nid,False)
        self.queue.clear()
        for nid in list(self.timers):
            self._cancel(nid)
        self.window.set_visible(False)

class NotificationAlertRuntime:
    def __init__(self,application,settings,center,service,layer_shell):
        self.settings=settings; self.center=center; self.service=service
        self.policy=NotificationAlertPolicy(settings); self.audio=AlertAudio()
        self.banners=_BannerStack(application,layer_shell,service,settings)
        center.subscribe_notifications(self._on_notification)
    def _on_notification(self,record):
        desktop=record.get("desktop_entry","")
        key=(desktop[:-8] if desktop.endswith(".desktop") else desktop) or record["app"]
        flat=record.get("actions",[])
        actions=[(str(flat[i]),str(flat[i+1])) for i in range(0,len(flat)-1,2)]
        n=AlertNotification(record["id"],record["app"],record["icon"],record["summary"],record["body"],
            actions,record["urgency"],record.get("expire_timeout",-1),record.get("sound_name",""),
            key.casefold(),record.get("suppress_sound",False))
        banner,sound=self.policy.decide(n)
        if banner: self.banners.show(n)
        elif n.id in self.banners.visible or any(item.id==n.id for item in self.banners.queue):
            self.banners.remove(n.id,False)
        if sound: self.audio.play(n)
    def on_dnd_changed(self,enabled):
        if enabled:
            self.banners.drop_for_dnd(self.settings.critical_bypass_dnd); self.audio.stop_all()
    def on_setting_changed(self,key,value):
        if key=="notificationSounds" and not value:
            self.audio.stop_all()
        elif key=="bannerTimeoutMs":
            self.banners.refresh_timeouts()
        elif key=="criticalBypassDnd" and self.settings.do_not_disturb:
            self.banners.drop_for_dnd(bool(value))

    def shutdown(self):
        self.banners.close_all(); self.audio.shutdown()
