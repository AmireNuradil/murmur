"""Global hotkeys by polling the physical key state (no hooks -> no stuck keys, no conflicts).

Hold dictate combo   -> push-to-talk (release to transcribe)
Double-tap combo     -> hands-free; press the combo again to finish
Hold command combo   -> command mode (or add the extra key while already holding)
Esc while recording  -> cancel
"""
import logging
import queue
import threading
import time

from . import winapi

log = logging.getLogger("murmur.hotkeys")

IDLE, HOLD, HANDSFREE, WAIT_RELEASE = range(4)


class HotkeyEngine(threading.Thread):
    def __init__(self, cfg, ctl):
        super().__init__(daemon=True, name="hotkeys")
        self.cfg = cfg
        self.ctl = ctl
        self.paused = False
        self.mouse_events = queue.Queue()   # filled by mouse.MouseButtons
        self.reload()

    def reload(self):
        try:
            self.k_dict = winapi.parse_hotkey(self.cfg.get("hotkey_dictate"))
            self.k_cmd = winapi.parse_hotkey(self.cfg.get("hotkey_command"))
            self.k_paste = winapi.parse_hotkey(self.cfg.get("hotkey_paste_last"))
            self.k_cancel = winapi.parse_hotkey(self.cfg.get("hotkey_cancel"))
            self.k_mode = winapi.parse_hotkey(self.cfg.get("hotkey_mode_toggle") or "ctrl+alt+m")
        except ValueError as e:
            log.error("%s – falling back to defaults", e)
            self.k_dict = winapi.parse_hotkey("ctrl+windows")
            self.k_cmd = winapi.parse_hotkey("ctrl+windows+alt")
            self.k_paste = winapi.parse_hotkey("ctrl+alt+shift+v")
            self.k_cancel = winapi.parse_hotkey("esc")
            self.k_mode = winapi.parse_hotkey("ctrl+alt+m")

    @staticmethod
    def _needs_dummy(keys):
        flat = {vk for alts in keys for vk in alts}
        return bool(flat & {winapi.VK_LWIN, winapi.VK_RWIN, winapi.VK_MENU, 0xA4, 0xA5})

    def run(self):
        state = IDLE
        mode = "dictate"
        active = self.k_dict
        press_t = 0.0
        last_tap = 0.0
        shortcut = False      # another key was pressed with the combo: a Windows shortcut
        tapped_at = 0.0       # a single short tap: say how it works, unless a second one follows
        armed = False          # hands-free: keys released once, waiting for the stop press
        paste_prev = False
        mode_prev = False
        cancel_prev = False
        fg_next = 0.0
        last_active = time.time()
        while True:
            # 125 checks/s while keys are in use, 33/s when nothing is happening (saves CPU all day;
            # the first press is seen at most 30 ms later, and the mic pre-roll covers that)
            time.sleep(0.008 if state != IDLE or time.time() - last_active < 1.5 else 0.03)
            try:
                if time.time() >= fg_next:
                    fg_next = time.time() + 0.25
                    self._update_passthrough(state == IDLE)
                if self.paused or not self.cfg.get("voice_enabled", True):
                    while not self.mouse_events.empty():
                        self.mouse_events.get_nowait()
                    if state in (HOLD, HANDSFREE):
                        self.ctl.on_cancel(silent=True)
                    state = IDLE
                    continue
                now = time.time()
                c_dn = winapi.combo_down(self.k_cmd)
                d_dn = winapi.combo_down(self.k_dict)
                esc = winapi.combo_down(self.k_cancel)
                esc_edge = esc and not cancel_prev
                cancel_prev = esc

                p_dn = winapi.combo_down(self.k_paste)
                if p_dn and not paste_prev and state == IDLE:
                    threading.Thread(target=self.ctl.on_paste_last, daemon=True).start()
                paste_prev = p_dn
                m_dn = winapi.combo_down(self.k_mode)
                if m_dn and not mode_prev and state == IDLE:
                    self.ctl.toggle_mode()
                mode_prev = m_dn
                if c_dn or d_dn or esc or p_dn or m_dn:
                    last_active = now

                # ---- mouse side buttons: one toggles dictation, the other is Enter
                try:
                    ev = self.mouse_events.get_nowait()
                except queue.Empty:
                    ev = None
                if ev:
                    last_active = now
                    if ev == self.cfg.get("mouse_dictate_button", "x1"):
                        if state == IDLE:
                            mode = "dictate"
                            self.ctl.on_start(mode)
                            self.ctl.on_handsfree()
                            state, armed = HANDSFREE, True
                        elif state in (HOLD, HANDSFREE):
                            self.ctl.on_stop()
                            state = WAIT_RELEASE
                    elif ev == self.cfg.get("mouse_enter_button", "x2"):
                        if state in (HOLD, HANDSFREE):
                            self.ctl.on_stop(enter=True)     # finish, insert, then send
                            state = WAIT_RELEASE
                        else:
                            threading.Thread(target=self.ctl.on_enter, daemon=True).start()
                    continue

                if state == IDLE:
                    if tapped_at and now - tapped_at > self.cfg.get("double_tap_window", 0.45):
                        tapped_at = 0.0
                        self.ctl.on_tapped()
                    if c_dn or d_dn:
                        tapped_at, shortcut = 0.0, False
                        mode = "command" if c_dn else "dictate"
                        active = self.k_cmd if c_dn else self.k_dict
                        if self._needs_dummy(active):
                            winapi.tap_dummy()
                        double = (now - last_tap) < self.cfg.get("double_tap_window", 0.45)
                        press_t = now
                        self.ctl.on_start(mode)
                        if double:
                            state, armed = HANDSFREE, False
                            self.ctl.on_handsfree()
                        else:
                            state = HOLD

                elif state == HOLD:
                    shortcut = shortcut or (now - press_t < 1.0 and winapi.other_key_down(active))
                    if esc_edge:
                        self.ctl.on_cancel()
                        state = WAIT_RELEASE
                        continue
                    if mode == "dictate" and c_dn:
                        mode, active = "command", self.k_cmd
                        winapi.tap_dummy()
                        self.ctl.on_mode(mode)
                    if not winapi.combo_down(active):
                        if now - press_t < self.cfg.get("tap_threshold", 0.30):
                            self.ctl.on_cancel(silent=True)
                            last_tap = now
                            tapped_at = now if mode == "dictate" and not shortcut else 0.0
                        else:
                            self.ctl.on_stop()
                            last_tap = 0.0
                        state = WAIT_RELEASE
                    elif self._too_long():
                        self.ctl.on_stop()
                        state = WAIT_RELEASE

                elif state == HANDSFREE:
                    if esc_edge:
                        self.ctl.on_cancel()
                        state = WAIT_RELEASE
                        continue
                    if not (c_dn or d_dn):
                        armed = True
                    elif armed:
                        if self._needs_dummy(self.k_dict):
                            winapi.tap_dummy()
                        self.ctl.on_stop()
                        last_tap = 0.0
                        state = WAIT_RELEASE
                    if self._too_long():
                        self.ctl.on_stop()
                        state = WAIT_RELEASE

                elif state == WAIT_RELEASE:
                    # wait until the combo is no longer fully held so we don't instantly restart
                    if not (c_dn or d_dn):
                        state = IDLE
            except Exception:
                log.exception("hotkey loop")
                state = IDLE
                time.sleep(0.2)

    def _update_passthrough(self, idle):
        """Side buttons belong to the game while a game / fullscreen app is in front
        (they were starting dictations inside CS2). Only switched while Murmur is idle."""
        mouse = getattr(self.ctl, "mouse", None)
        if mouse is None or not idle:
            return
        hwnd = winapi.user32.GetForegroundWindow()
        if hwnd != getattr(self, "_fg_hwnd", -1):        # -1: no window in front yet (None) counts as a change
            self._fg_hwnd = hwnd
            try:
                self._fg_app = winapi.foreground().get("app", "")
            except Exception:
                self._fg_app = ""
        games = {a.lower() for a in (self.cfg.get("mouse_passthrough_apps") or [])}
        # Full screen usually means a game. Not in apps people write in: there the button must work, or it looks broken
        # (measured: it was off for 30 minutes in a full-screen chat app and 200 in the browser within a week).
        writes = self._fg_app in {a.lower() for a in (self.cfg.get("mouse_fullscreen_apps") or [])}
        through = self._fg_app in games or (self.cfg.get("mouse_passthrough_fullscreen", True) and not writes
                                            and winapi.is_fullscreen(hwnd))
        if through != mouse.passthrough:
            mouse.passthrough = through
            log.info("Mouse side buttons %s (%s)", "passed to the app" if through else "active", self._fg_app or "?")

    def _too_long(self):
        return self.ctl.recorder.elapsed() > self.cfg.get("max_record_seconds", 900)
