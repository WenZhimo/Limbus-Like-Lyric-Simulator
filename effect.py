import sys
import random
import math
from PyQt5.QtWidgets import QApplication, QMainWindow
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QPainter, QColor, QFont, QFontMetrics, QPen, QPainterPath, QTransform


OVERLAY_EDGE_GUARD_PX = 8


def overlay_work_area():
    screen = QApplication.primaryScreen()
    if screen is None:
        return None
    rect = screen.availableGeometry()
    if rect.isNull():
        rect = screen.geometry()
    guard = OVERLAY_EDGE_GUARD_PX
    if guard > 0 and rect.width() > guard * 2 and rect.height() > guard * 2:
        rect = rect.adjusted(guard, guard, -guard, -guard)
    return rect


def disable_windows_dwm_shadow(widget):
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi
        hwnd = wintypes.HWND(int(widget.winId()))

        if sys.maxsize > 2 ** 32:
            get_window_long = user32.GetWindowLongPtrW
            set_window_long = user32.SetWindowLongPtrW
        else:
            get_window_long = user32.GetWindowLongW
            set_window_long = user32.SetWindowLongW
        get_window_long.argtypes = [wintypes.HWND, ctypes.c_int]
        get_window_long.restype = ctypes.c_longlong if sys.maxsize > 2 ** 32 else ctypes.c_long
        set_window_long.argtypes = [wintypes.HWND, ctypes.c_int, get_window_long.restype]
        set_window_long.restype = get_window_long.restype

        GWL_STYLE = -16
        GWL_EXSTYLE = -20
        WS_CAPTION = 0x00C00000
        WS_THICKFRAME = 0x00040000
        WS_SYSMENU = 0x00080000
        WS_MINIMIZEBOX = 0x00020000
        WS_MAXIMIZEBOX = 0x00010000
        WS_EX_APPWINDOW = 0x00040000
        WS_EX_LAYERED = 0x00080000
        WS_EX_TRANSPARENT = 0x00000020
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_NOACTIVATE = 0x08000000

        style = get_window_long(hwnd, GWL_STYLE)
        style &= ~(WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX)
        set_window_long(hwnd, GWL_STYLE, style)

        ex_style = get_window_long(hwnd, GWL_EXSTYLE)
        ex_style |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        ex_style &= ~WS_EX_APPWINDOW
        set_window_long(hwnd, GWL_EXSTYLE, ex_style)

        policy = ctypes.c_int(1)  # DWMNCRP_DISABLED
        dwmapi.DwmSetWindowAttribute(
            hwnd,
            2,  # DWMWA_NCRENDERING_POLICY
            ctypes.byref(policy),
            ctypes.sizeof(policy),
        )

        color_none = ctypes.c_uint(0xFFFFFFFE)
        for attr in (34, 35, 36):  # border, caption, text color on Windows 11
            try:
                dwmapi.DwmSetWindowAttribute(
                    hwnd,
                    attr,
                    ctypes.byref(color_none),
                    ctypes.sizeof(color_none),
                )
            except Exception:
                pass

        SWP_NOSIZE = 0x0001
        SWP_NOMOVE = 0x0002
        SWP_NOZORDER = 0x0004
        SWP_NOACTIVATE = 0x0010
        SWP_FRAMECHANGED = 0x0020
        user32.SetWindowPos(
            hwnd, None, 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
        )
    except Exception:
        pass


LINES = [
    "我直接一个闪现接金身然后白给",
    "队友呢队友呢救一下啊",
    "这波操作下饭得我连干三碗米饭",
    "你的素养很差不如我的一键喊话",
    "别吵别吵这里关键团",
    "感觉你这个人机有点过于智能了",
    "破防了家人们谁懂啊",
    "从未如此美妙的开局双手离开键盘",
    "你是来拉屎的吧",
    "急了急了有人急了",
    "典中典之典中典",
    "这游戏蒸馍玩啊",
    "我起了被秒了有什么好说的",
    "不会玩能不能别选这个啊",
    "我的我的我的我的",
    "哈基米哈基米胖宝宝",
    "兄弟你什么段位啊",
    "人不行别怪路不平",
    "完了全完了",
    "原神启动",
]

class FadingLine:
    def __init__(self, text, font, x, y, angle, color, stroke_color, spacing, persp_transform):
        self.text = text
        self.font = font
        self.x = x
        self.y = y
        self.angle = angle
        self.color = QColor(color)
        self.stroke_color = QColor(stroke_color)
        self.spacing = spacing
        self.persp_transform = persp_transform
        self.alpha = 255
        self.fade_speed = 8
        self.rise_speed = 1.5

    def update(self):
        self.alpha = max(0, self.alpha - self.fade_speed)
        self.y -= self.rise_speed
        return self.alpha > 0

    def draw(self, painter):
        if self.alpha <= 0:
            return
        painter.save()
        # 淡出也用同样的透视
        painter.setTransform(self.persp_transform, True)
        painter.translate(self.x, self.y)
        font = QFont(self.font)
        fm = QFontMetrics(font)
        th = fm.height()
        angle_rad = math.radians(self.angle)
        shadow_c = QColor(self.stroke_color)
        shadow_c.setAlpha(self.alpha)
        text_c = QColor(self.color)
        text_c.setAlpha(self.alpha)

        cursor = 0
        for ch in self.text:
            cw = fm.horizontalAdvance(ch)
            ox = cursor * math.cos(angle_rad)
            oy = cursor * math.sin(angle_rad)

            path_shadow = QPainterPath()
            path_shadow.addText(ox + 3, oy + 3 + th/3, font, ch)
            painter.setPen(Qt.NoPen)
            painter.setBrush(shadow_c)
            painter.drawPath(path_shadow)

            path_text = QPainterPath()
            path_text.addText(ox, oy + th/3, font, ch)
            painter.setPen(Qt.NoPen)
            painter.setBrush(text_c)
            painter.drawPath(path_text)

            cursor += cw + self.spacing
        painter.restore()


class TestWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        flags = (
            Qt.FramelessWindowHint |
            Qt.WindowStaysOnTopHint |
            Qt.Tool |
            Qt.WindowTransparentForInput
        )
        no_focus = getattr(Qt, 'WindowDoesNotAcceptFocus', None)
        if no_focus is not None:
            flags |= no_focus
        no_shadow = getattr(Qt, 'NoDropShadowWindowHint', None)
        if no_shadow is not None:
            flags |= no_shadow
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        screen = overlay_work_area()
        if screen is not None:
            self.setGeometry(screen)
        disable_windows_dwm_shadow(self)
        self.screen_w = screen.width() if screen is not None else self.width()
        self.screen_h = screen.height() if screen is not None else self.height()

        self.text_color = QColor("#fffeef")
        self.stroke_color = QColor("#d8a523")
        self.font = QFont("Microsoft YaHei", 28, QFont.Bold)
        self.spacing = 5
        self.shake_intensity = 2
        self.perspective_enabled = True
        self.perspective_strength = 1.0

        self.current_text = ""
        self.char_index = 0
        self.x = 500
        self.y = 300
        self.angle = random.randint(-10, 10)
        self.char_shakes = []
        self.fading_lines = []

        self.persp_transform = QTransform()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.show_next)
        self.shake_timer = QTimer(self)
        self.shake_timer.timeout.connect(self.update_shake)
        self.fade_timer = QTimer(self)
        self.fade_timer.timeout.connect(self.update_fading)
        self.fade_timer.start(30)

        self.next_sentence()

    def showEvent(self, event):
        super().showEvent(event)
        disable_windows_dwm_shadow(self)

    def compute_perspective(self):
        if not self.perspective_enabled:
            self.persp_transform = QTransform()
            return
        rel_x = (self.x - self.screen_w / 2) / (self.screen_w / 2)
        rel_y = (self.y - self.screen_h / 2) / (self.screen_h / 2)
        persp_x = 0.00005 * self.perspective_strength * rel_x
        persp_y = 0.0003 * self.perspective_strength * rel_y
        
        # 水平补偿：右边稍微放大
        scale_x = 1.0 + 0.03 * self.perspective_strength * max(0, rel_x)
        
        self.persp_transform = QTransform()
        self.persp_transform.setMatrix(scale_x, 0, persp_x,
                                       0, 1, persp_y,
                                       0, 0, 1)

    def next_sentence(self):
        if self.current_text and self.char_index > 0:
            fading = FadingLine(
                self.current_text[:self.char_index], self.font,
                self.x, self.y, self.angle,
                self.text_color, self.stroke_color, self.spacing,
                self.persp_transform
            )
            self.fading_lines.append(fading)

        line = random.choice(LINES)
        self.current_text = line
        self.char_index = 0
        self.char_shakes = [{'x': 0, 'y': 0, 'target_x': 0, 'target_y': 0} for _ in line]
        self.x = random.randint(300, self.screen_w - 300)
        self.y = random.randint(200, self.screen_h - 200)
        self.angle = random.randint(-10, 10)
        self.compute_perspective()
        self.timer.start(100)
        self.shake_timer.start(143)

    def show_next(self):
        if self.char_index < len(self.current_text):
            self.char_index += 1
            self.update()
        else:
            self.timer.stop()
            QTimer.singleShot(2000, self.next_sentence)

    def update_shake(self):
        for s in self.char_shakes:
            s['target_x'] = random.randint(-self.shake_intensity, self.shake_intensity)
            s['target_y'] = random.randint(-self.shake_intensity, self.shake_intensity)
            s['x'] += (s['target_x'] - s['x']) * 0.3
            s['y'] += (s['target_y'] - s['y']) * 0.3
        self.update()

    def update_fading(self):
        if not self.fading_lines:
            return
        self.fading_lines = [f for f in self.fading_lines if f.update()]
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        for f in self.fading_lines:
            f.draw(painter)

        draw_text = self.current_text[:self.char_index]
        if not draw_text:
            return

        font = QFont(self.font)
        fm = QFontMetrics(font)
        th = fm.height()
        angle_rad = math.radians(self.angle)

        painter.save()
        if self.perspective_enabled:
            painter.setTransform(self.persp_transform, True)
        painter.translate(self.x, self.y)

        cursor = 0
        for i, ch in enumerate(draw_text):
            sx = self.char_shakes[i]['x'] if i < len(self.char_shakes) else 0
            sy = self.char_shakes[i]['y'] if i < len(self.char_shakes) else 0
            cw = fm.horizontalAdvance(ch)
            ox = cursor * math.cos(angle_rad)
            oy = cursor * math.sin(angle_rad)

            path_shadow = QPainterPath()
            path_shadow.addText(ox + sx + 3, oy + sy + 3 + th/3, font, ch)
            painter.setPen(Qt.NoPen)
            painter.setBrush(self.stroke_color)
            painter.drawPath(path_shadow)

            path_text = QPainterPath()
            path_text.addText(ox + sx, oy + sy + th/3, font, ch)
            painter.setPen(Qt.NoPen)
            painter.setBrush(self.text_color)
            painter.drawPath(path_text)

            cursor += cw + self.spacing

        painter.restore()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            QApplication.quit()

if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = TestWindow()
    w.show()
    app.exec_()
