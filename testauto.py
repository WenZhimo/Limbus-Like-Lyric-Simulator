import sys
import asyncio
import difflib
import random
import re
import time
import math
import json
import os
import requests
import urllib.parse
import subprocess
import base64
import win32gui
import win32process
import win32api
import win32con
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QTextEdit, QPushButton, QLabel, QSlider, QColorDialog, QSpinBox,
    QFontComboBox, QComboBox, QCheckBox, QInputDialog, QMessageBox,
    QDoubleSpinBox, QScrollArea, QAction, QMenu, QSystemTrayIcon
)
from PyQt5.QtCore import Qt, QTimer, QRectF, QThread, pyqtSignal
from PyQt5.QtGui import (
    QPainter, QColor, QFont, QFontMetrics, QPen, QPainterPath, QTransform, QIcon
)

CONFIG_FILE = "lyric_config.json"
APP_ICON_FILE = "cutout.png"
CLOSE_ACTION_ASK = "ask"
CLOSE_ACTION_EXIT = "exit"
CLOSE_ACTION_TRAY = "tray"
VALID_CLOSE_ACTIONS = {CLOSE_ACTION_ASK, CLOSE_ACTION_EXIT, CLOSE_ACTION_TRAY}
OVERLAY_EDGE_GUARD_PX = 8
LYRIC_MAX_LINE_WIDTH_RATIO = 0.56
LYRIC_MAX_LINE_WIDTH_PX = 1180
LYRIC_MIN_LINE_WIDTH_PX = 420
LYRIC_SAFE_MARGIN_PX = 64
LYRIC_ALLOWED_OVERFLOW_RATIO = 0.12
LYRIC_ALLOWED_OVERFLOW_PX = 72


def resource_path(filename):
    base_dir = getattr(sys, '_MEIPASS', os.path.abspath(os.path.dirname(__file__)))
    return os.path.join(base_dir, filename)


def app_icon():
    path = resource_path(APP_ICON_FILE)
    return QIcon(path) if os.path.exists(path) else QIcon()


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

# ==================== 默认播放器配置 ====================
DEFAULT_PLAYERS = {
    "网易云音乐": {
        "process": "cloudmusic.exe",
        "pattern": r'^(.+)\s*-\s*(.+?)$'
    },
    "酷狗音乐": {
        "process": "kgmusic.exe",
        "pattern": r'^(.+)\s*-\s*(.+?)$'
    },
    "QQ音乐": {
        "process": "QQMusic.exe",
        "pattern": r'^(.+)\s*-\s*(.+?)$'
    }
}

# ==================== 歌词搜索引擎 ====================
class LyricSearchEngine:
    HEADERS = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'Referer': 'https://music.163.com/'
    }

    @staticmethod
    def _empty_result(error="", duration=0, song_id=None,
                      matched_title='', matched_artist='', lyric_source=''):
        return {
            'ok': False,
            'lrc': '',
            'tlyric': '',
            'klyric': '',
            'romalrc': '',
            'text': '',
            'duration': duration,
            'song_id': song_id,
            'matched_title': matched_title,
            'matched_artist': matched_artist,
            'lyric_source': lyric_source,
            'error': error or "未找到歌词"
        }

    @staticmethod
    def _ok_result(lrc, tlyric, duration, lyric_mode='original', song_id=None,
                   matched_title='', matched_artist='', klyric='', romalrc='',
                   lyric_source=''):
        if LyricSearchEngine._looks_like_no_lyrics(lrc, tlyric):
            return LyricSearchEngine._empty_result(
                "纯音乐或暂无歌词", duration,
                song_id=song_id,
                matched_title=matched_title,
                matched_artist=matched_artist,
                lyric_source=lyric_source
            )
        text = build_display_lrc(lrc, tlyric, lyric_mode)
        if not text.strip():
            return LyricSearchEngine._empty_result(
                "歌词为空", duration,
                song_id=song_id,
                matched_title=matched_title,
                matched_artist=matched_artist,
                lyric_source=lyric_source
            )
        return {
            'ok': True,
            'lrc': lrc or '',
            'tlyric': tlyric or '',
            'klyric': klyric or '',
            'romalrc': romalrc or '',
            'text': text,
            'duration': duration or 0,
            'song_id': song_id,
            'matched_title': matched_title,
            'matched_artist': matched_artist,
            'lyric_source': lyric_source,
            'error': ''
        }

    @staticmethod
    def _looks_like_no_lyrics(lrc, tlyric):
        markers = (
            '纯音乐', '暂无歌词', '暂无填词', '无歌词', '没有歌词',
            '敬请欣赏', '请欣赏', 'instrumental', 'no lyric', 'no lyrics'
        )
        visible_lines = []
        for payload in (lrc, tlyric):
            for raw_line in str(payload or '').splitlines():
                text = re.sub(r'\[[^\]]+\]', '', raw_line).strip()
                if text and not text.lower().startswith('by:'):
                    visible_lines.append(text)
        if not visible_lines:
            return False
        compact = ''.join(visible_lines).lower()
        return any(marker in compact for marker in markers) and (
            len(visible_lines) <= 3 or len(compact) <= 40
        )

    @staticmethod
    def _normalize(value):
        value = (value or '').lower()
        value = re.sub(r'[\s\-_·・.。:：,，/\\|]+', '', value)
        return value

    @staticmethod
    def _valid_song_id(song_id):
        text = str(song_id or '').strip()
        return text.isdigit() and int(text) > 0

    @staticmethod
    def _lyric_text(section):
        if isinstance(section, dict):
            return section.get('lyric') or ''
        if isinstance(section, str):
            return section
        return ''

    @staticmethod
    def _extract_lyric_fields(payload):
        if not isinstance(payload, dict):
            payload = {}
        data = payload.get('data')
        if not isinstance(data, dict):
            data = payload
        return {
            'lrc': LyricSearchEngine._lyric_text(data.get('lrc')),
            'tlyric': LyricSearchEngine._lyric_text(data.get('tlyric')),
            'klyric': LyricSearchEngine._lyric_text(data.get('klyric')),
            'romalrc': LyricSearchEngine._lyric_text(data.get('romalrc')),
            'nolyric': bool(
                data.get('nolyric') or
                data.get('pureMusic') or
                payload.get('nolyric') or
                payload.get('pureMusic')
            ),
            'uncollected': bool(data.get('uncollected') or payload.get('uncollected')),
        }

    @staticmethod
    def _netease_lyric_cache_paths(song_id):
        song_id = str(song_id or '').strip()
        if not song_id:
            return []
        bases = []
        local_app_data = os.environ.get('LOCALAPPDATA')
        if local_app_data:
            bases.extend([
                os.path.join(local_app_data, 'NetEase', 'CloudMusic', 'webdata', 'lyric'),
                os.path.join(local_app_data, 'Netease', 'CloudMusic', 'webdata', 'lyric'),
            ])
        bases.append(os.path.expanduser(
            r'~\AppData\Local\NetEase\CloudMusic\webdata\lyric'
        ))

        seen = set()
        paths = []
        for base in bases:
            path = os.path.normpath(os.path.join(base, song_id))
            key = os.path.normcase(path)
            if key not in seen:
                seen.add(key)
                paths.append(path)
        return paths

    @staticmethod
    def _read_netease_lyric_cache(song_id):
        for path in LyricSearchEngine._netease_lyric_cache_paths(song_id):
            if not os.path.isfile(path):
                continue
            last_error = ""
            for encoding in ('utf-8-sig', 'utf-8'):
                try:
                    with open(path, 'r', encoding=encoding) as f:
                        return json.load(f), path
                except UnicodeDecodeError as exc:
                    last_error = str(exc)
                    continue
                except json.JSONDecodeError as exc:
                    raise ValueError(f"本地歌词缓存 JSON 解析失败：{path}：{exc}") from exc
            raise ValueError(f"本地歌词缓存读取失败：{path}：{last_error}")
        return None, ''

    @staticmethod
    def _song_id_lyric_urls(song_id):
        song_id = urllib.parse.quote(str(song_id))
        return [
            f"https://music.163.com/api/song/lyric?id={song_id}&lv=-1&kv=1&tv=-1",
            f"https://music.163.com/api/song/lyric?os=pc&id={song_id}&lv=-1&tv=-1",
        ]

    @staticmethod
    def search_netease_by_id(song_id, lyric_mode='original', title='',
                             artist='', duration=0):
        if not LyricSearchEngine._valid_song_id(song_id):
            return LyricSearchEngine._empty_result("缺少有效网易云歌曲 ID", duration)

        song_id = str(song_id).strip()
        last_error = ""
        try:
            cached_payload, cache_path = LyricSearchEngine._read_netease_lyric_cache(song_id)
            if cached_payload is not None:
                fields = LyricSearchEngine._extract_lyric_fields(cached_payload)
                if fields['nolyric'] or fields['uncollected']:
                    return LyricSearchEngine._empty_result(
                        "纯音乐或暂无歌词", duration,
                        song_id=song_id,
                        matched_title=title,
                        matched_artist=artist,
                        lyric_source='neteaseCache'
                    )
                if fields['lrc'].strip() or fields['tlyric'].strip():
                    return LyricSearchEngine._ok_result(
                        fields['lrc'], fields['tlyric'], duration, lyric_mode,
                        song_id=song_id,
                        matched_title=title,
                        matched_artist=artist,
                        klyric=fields['klyric'],
                        romalrc=fields['romalrc'],
                        lyric_source='neteaseCache'
                    )
                last_error = f"本地歌词缓存为空：{cache_path}"
        except Exception as exc:
            last_error = str(exc)

        api_errors = []
        for url in LyricSearchEngine._song_id_lyric_urls(song_id):
            for attempt in range(2):
                try:
                    resp = requests.get(url, headers=LyricSearchEngine.HEADERS, timeout=8)
                    resp.encoding = 'utf-8'
                    resp.raise_for_status()
                    payload = resp.json()
                    fields = LyricSearchEngine._extract_lyric_fields(payload)
                    if fields['nolyric'] or fields['uncollected']:
                        return LyricSearchEngine._empty_result(
                            "纯音乐或暂无歌词", duration,
                            song_id=song_id,
                            matched_title=title,
                            matched_artist=artist,
                            lyric_source='neteaseSongIdApi'
                        )
                    if fields['lrc'].strip() or fields['tlyric'].strip():
                        return LyricSearchEngine._ok_result(
                            fields['lrc'], fields['tlyric'], duration, lyric_mode,
                            song_id=song_id,
                            matched_title=title,
                            matched_artist=artist,
                            klyric=fields['klyric'],
                            romalrc=fields['romalrc'],
                            lyric_source='neteaseSongIdApi'
                        )
                    api_errors.append("网易云 songId 接口返回空歌词")
                    break
                except Exception as exc:
                    api_errors.append(str(exc))
                    if attempt == 0:
                        time.sleep(0.3)

        details = "；".join([msg for msg in [last_error] + api_errors if msg])
        return LyricSearchEngine._empty_result(
            f"网易云 songId 歌词获取失败：{details or '未知错误'}",
            duration,
            song_id=song_id,
            matched_title=title,
            matched_artist=artist,
            lyric_source='neteaseSongIdApi'
        )

    @staticmethod
    def _artist_names(song):
        artists = song.get('artists') or song.get('ar') or []
        names = []
        for artist in artists:
            name = artist.get('name') if isinstance(artist, dict) else str(artist)
            if name:
                names.append(name)
        return names

    @staticmethod
    def _song_score(song, target_name, target_artist):
        candidate_name = song.get('name', '')
        target_name_n = LyricSearchEngine._normalize(target_name)
        candidate_name_n = LyricSearchEngine._normalize(candidate_name)
        if not target_name_n or not candidate_name_n:
            name_score = 0
        elif target_name_n == candidate_name_n:
            name_score = 100
        elif target_name_n in candidate_name_n or candidate_name_n in target_name_n:
            name_score = 88
        else:
            name_score = int(difflib.SequenceMatcher(None, target_name_n, candidate_name_n).ratio() * 80)

        target_artist_n = LyricSearchEngine._normalize(target_artist)
        artist_names = LyricSearchEngine._artist_names(song)
        artist_score = 0
        if target_artist_n:
            for name in artist_names:
                name_n = LyricSearchEngine._normalize(name)
                if target_artist_n == name_n:
                    artist_score = max(artist_score, 40)
                elif target_artist_n in name_n or name_n in target_artist_n:
                    artist_score = max(artist_score, 30)
                else:
                    artist_score = max(artist_score, int(difflib.SequenceMatcher(None, target_artist_n, name_n).ratio() * 25))
        return name_score + artist_score

    @staticmethod
    def search_netease(song_name, artist="", lyric_mode='original',
                       song_id=None, duration=0):
        if LyricSearchEngine._valid_song_id(song_id):
            return LyricSearchEngine.search_netease_by_id(
                song_id, lyric_mode,
                title=song_name or '',
                artist=artist or '',
                duration=duration or 0
            )

        last_error = ""
        keyword = f"{song_name} {artist}".strip()
        if not keyword:
            return LyricSearchEngine._empty_result("缺少歌名")
        for attempt in range(2):
            try:
                url = f"https://music.163.com/api/search/get?s={urllib.parse.quote(keyword)}&type=1&limit=20"
                resp = requests.get(url, headers=LyricSearchEngine.HEADERS, timeout=8)
                resp.encoding = 'utf-8'
                resp.raise_for_status()
                data = resp.json()
                songs = data.get('result', {}).get('songs', [])
                if not songs:
                    return LyricSearchEngine._empty_result(f"网易云未找到「{keyword}」")
                song = max(songs, key=lambda item: LyricSearchEngine._song_score(item, song_name, artist))
                song_id = song.get('id')
                if not song_id:
                    return LyricSearchEngine._empty_result("网易云返回结果缺少歌曲 ID")
                duration = song.get('duration', 0)
                lyric_url = f"https://music.163.com/api/song/lyric?id={song_id}&lv=-1&kv=1&tv=-1"
                lrc_resp = requests.get(lyric_url, headers=LyricSearchEngine.HEADERS, timeout=8)
                lrc_resp.encoding = 'utf-8'
                lrc_resp.raise_for_status()
                lrc_data = lrc_resp.json()
                if lrc_data.get('nolyric') or lrc_data.get('uncollected'):
                    return LyricSearchEngine._empty_result(
                        "纯音乐或暂无歌词", duration,
                        song_id=song_id,
                        matched_title=song.get('name', ''),
                        matched_artist=" / ".join(LyricSearchEngine._artist_names(song)),
                        lyric_source='neteaseSearch'
                    )
                lrc = lrc_data.get('lrc', {}).get('lyric', '') or ''
                tlyric = lrc_data.get('tlyric', {}).get('lyric', '') or ''
                if not lrc.strip() and not tlyric.strip():
                    return LyricSearchEngine._empty_result(
                        "网易云返回空歌词", duration,
                        song_id=song_id,
                        matched_title=song.get('name', ''),
                        matched_artist=" / ".join(LyricSearchEngine._artist_names(song)),
                        lyric_source='neteaseSearch'
                    )
                matched_artist = " / ".join(LyricSearchEngine._artist_names(song))
                return LyricSearchEngine._ok_result(
                    lrc, tlyric, duration, lyric_mode,
                    song_id=song_id,
                    matched_title=song.get('name', ''),
                    matched_artist=matched_artist,
                    lyric_source='neteaseSearch'
                )
            except Exception as e:
                last_error = str(e)
                if attempt == 0:
                    time.sleep(0.3)
        return LyricSearchEngine._empty_result(f"网易云歌词获取失败：{last_error}")

    @staticmethod
    def _legacy_pair_to_result(pair, lyric_mode='original'):
        lrc, tlyric, duration = pair
        return LyricSearchEngine._ok_result(lrc, tlyric, duration, lyric_mode) if (lrc or tlyric) else LyricSearchEngine._empty_result("歌词获取失败", duration)

    @staticmethod
    def search_netease_legacy(song_name, artist=""):
        try:
            keyword = f"{song_name} {artist}".strip()
            url = f"http://music.163.com/api/search/get?s={urllib.parse.quote(keyword)}&type=1&limit=1"
            resp = requests.get(url, headers=LyricSearchEngine.HEADERS, timeout=5)
            data = resp.json()
            songs = data.get('result', {}).get('songs', [])
            if songs:
                song = songs[0]
                song_id = song['id']
                duration = song.get('duration', 0)
                lyric_url = f"http://music.163.com/api/song/lyric?id={song_id}&lv=1&kv=1&tv=-1"
                lrc_resp = requests.get(lyric_url, headers=LyricSearchEngine.HEADERS, timeout=5)
                lrc_data = lrc_resp.json()
                lrc = lrc_data.get('lrc', {}).get('lyric', '')
                tlyric = lrc_data.get('tlyric', {}).get('lyric', '')
                return lrc, tlyric, duration
            return None, None, 0
        except:
            return None, None, 0

    @staticmethod
    def search_qq(song_name, artist=""):

        try:
            keyword = f"{song_name} {artist}".strip()
            search_url = f"https://c.y.qq.com/soso/fcgi-bin/client_search_cp?p=1&n=1&w={urllib.parse.quote(keyword)}&format=json"
            headers = {**LyricSearchEngine.HEADERS, 'Referer': 'https://y.qq.com/'}
            resp = requests.get(search_url, headers=headers, timeout=5)
            data = resp.json()
            songs = data.get('data', {}).get('song', {}).get('list', [])
            if songs:
                song = songs[0]
                songmid = song.get('songmid') or song.get('media_mid')
                duration = song.get('interval', 0) * 1000
                lyric_url = f"https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg?songmid={songmid}&format=json&nobase64=1"
                lrc_resp = requests.get(lyric_url, headers=headers, timeout=5)
                lrc_data = lrc_resp.json()
                lyric = lrc_data.get('lyric', '')
                # 不需要 base64 解码
                if lyric and lyric.strip() and '[' in lyric:
                    return lyric, None, duration
            return None, None, 0
        except Exception as e:
            print(f"QQ搜索出错: {e}")
            return None, None, 0

    @staticmethod
    def search_kugou(song_name, artist=""):
        try:
            keyword = f"{song_name} {artist}".strip()
            search_url = f"http://mobilecdn.kugou.com/api/v3/search/song?format=json&keyword={urllib.parse.quote(keyword)}&page=1&pagesize=1"
            resp = requests.get(search_url, headers=LyricSearchEngine.HEADERS, timeout=5)
            data = resp.json()
            songs = data.get('data', {}).get('info', [])
            if songs:
                song = songs[0]
                song_hash = song.get('hash')
                duration = song.get('duration', 0) * 1000
                lyric_url = f"http://m.kugou.com/app/i/krc.php?cmd=100&hash={song_hash}&timelength=999999"
                lrc_resp = requests.get(lyric_url, headers=LyricSearchEngine.HEADERS, timeout=5)
                lyric = lrc_resp.text
                if lyric and 'krc' not in lyric and lyric.strip():
                    return lyric, None, duration
            return None, None, 0
        except:
            return None, None, 0

    @staticmethod
    def search(song_name, artist="", source="网易云", lyric_mode='original',
               song_id=None, duration=0):
        if source == "网易云":
            return LyricSearchEngine.search_netease(
                song_name, artist, lyric_mode,
                song_id=song_id,
                duration=duration
            )
        elif source == "QQ音乐":
            return LyricSearchEngine._legacy_pair_to_result(
                LyricSearchEngine.search_qq(song_name, artist), lyric_mode)
        elif source == "酷狗":
            return LyricSearchEngine._legacy_pair_to_result(
                LyricSearchEngine.search_kugou(song_name, artist), lyric_mode)
        else:
            return LyricSearchEngine._empty_result("未知歌词源")

# ==================== 后台任务 ====================
class LyricFetchWorker(QThread):
    result_ready = pyqtSignal(dict)

    def __init__(self, song, artist, source, lyric_mode,
                 song_id=None, duration_ms=0, context=None, parent=None):
        super().__init__(parent)
        self.song = song
        self.artist = artist
        self.source = source
        self.lyric_mode = lyric_mode
        self.song_id = song_id
        self.duration_ms = duration_ms or 0
        self.context = context or {}

    def run(self):
        result = LyricSearchEngine.search(
            self.song, self.artist, self.source, self.lyric_mode,
            song_id=self.song_id,
            duration=self.duration_ms
        )
        result['requested_song'] = self.song
        result['requested_artist'] = self.artist
        result['source'] = self.source
        result['lyric_mode'] = self.lyric_mode
        if LyricSearchEngine._valid_song_id(self.song_id) and not result.get('song_id'):
            result['song_id'] = self.song_id
        result['context'] = self.context
        self.result_ready.emit(result)


class NeteaseMediaSessionWorker(QThread):
    snapshot_ready = pyqtSignal(dict)
    error = pyqtSignal(str)

    def __init__(self, interval_ms=500, parent=None):
        super().__init__(parent)
        self.interval_ms = interval_ms
        self._running = True
        self._webdb_path = None
        self._history_identity = None
        self._history_paused_since_ms = None
        self._history_pause_accumulated_ms = 0
        self._history_position_ms = None
        self._memory_pid = None
        self._memory_handle = None
        self._memory_progress_addr = None
        self._memory_scan_at_ms = 0
        self._memory_track_identity = None
        self._last_memory_position_ms = None
        self._last_memory_seen_ms = 0
        self._memory_dynamic_until_ms = 0
        self._memory_static_count = 0
        self._memory_effective_playing = False
        self._session_clock_track_identity = None
        self._session_clock_start_ms = None
        self._session_clock_position_ms = 0
        self._cloudmusic_detector = None
        self._cloudmusic_detector_started = False
        self._cloudmusic_detector_error = ""

    def stop(self):
        self._running = False
        self._stop_cloudmusic_detector()
        self._close_memory_handle()

    def _start_cloudmusic_detector(self):
        if self._cloudmusic_detector_started:
            return
        self._cloudmusic_detector_started = True
        try:
            from cloudmusic_detector import CloudMusic
            self._cloudmusic_detector = CloudMusic(
                poll_interval=max(0.15, self.interval_ms / 1000)
            )
            self._cloudmusic_detector.start()
            self._cloudmusic_detector_error = ""
        except Exception as exc:
            self._cloudmusic_detector = None
            self._cloudmusic_detector_error = str(exc)

    def _stop_cloudmusic_detector(self):
        detector = self._cloudmusic_detector
        self._cloudmusic_detector = None
        if not detector:
            return
        try:
            detector.stop()
        except Exception:
            pass

    def _cloudmusic_detector_snapshot(self):
        detector = self._cloudmusic_detector
        if not detector:
            return None
        try:
            state = detector.state
            if not state or not getattr(state, 'has_track', False):
                return None
            track = state.track
            title = getattr(track, 'name', '') or ''
            artists = getattr(track, 'artists', ()) or ()
            artist = (
                getattr(track, 'artist_str', '') or
                " / ".join(str(name) for name in artists if name)
            )
            raw_song_id = (
                getattr(track, 'id', None) or
                getattr(track, 'song_id', None) or
                getattr(track, 'songId', None)
            )
            song_id = (
                str(raw_song_id).strip()
                if LyricSearchEngine._valid_song_id(raw_song_id)
                else None
            )
            duration_ms = int(max(0, getattr(track, 'duration', 0) or 0) * 1000)
            position_ms = int(max(0, getattr(state, 'position', 0) or 0) * 1000)
            if duration_ms > 0:
                position_ms = min(position_ms, duration_ms)
            if not title:
                return None
            return {
                'available': True,
                'source_app': 'cloudmusic_detector',
                'title': title,
                'artist': artist,
                'song_id': song_id,
                'position_ms': position_ms,
                'duration_ms': duration_ms,
                'playing': bool(getattr(state, 'is_playing', False)),
                'position_source': 'cloudmusicElog',
                'status': None,
                'reason': ''
            }
        except Exception as exc:
            self._cloudmusic_detector_error = str(exc)
            return None

    def _reset_memory_progress_state(self):
        self._last_memory_position_ms = None
        self._last_memory_seen_ms = 0
        self._memory_dynamic_until_ms = 0
        self._memory_static_count = 0
        self._memory_effective_playing = False

    def _reset_session_clock(self, track_identity, now_ms, position_ms=0, playing=False):
        self._session_clock_track_identity = track_identity
        self._session_clock_position_ms = max(0, int(position_ms or 0))
        self._session_clock_start_ms = (
            now_ms - self._session_clock_position_ms if playing else None
        )

    def _sync_session_clock(self, position_ms, now_ms, playing):
        self._session_clock_position_ms = max(0, int(position_ms or 0))
        self._session_clock_start_ms = (
            now_ms - self._session_clock_position_ms if playing else None
        )

    def _session_clock_progress(self, playing, duration_ms, now_ms):
        if playing:
            if self._session_clock_start_ms is None:
                self._session_clock_start_ms = now_ms - self._session_clock_position_ms
            position_ms = max(0, int(now_ms - self._session_clock_start_ms))
        else:
            if self._session_clock_start_ms is not None:
                self._session_clock_position_ms = max(
                    0, int(now_ms - self._session_clock_start_ms))
                self._session_clock_start_ms = None
            position_ms = self._session_clock_position_ms
        if duration_ms > 0:
            position_ms = min(position_ms, duration_ms)
        self._session_clock_position_ms = position_ms
        return {
            'position_ms': position_ms,
            'position_source': 'sessionClock'
        }

    @staticmethod
    def _td_ms(value):
        if not value:
            return 0
        return max(0, int(value.total_seconds() * 1000))

    @staticmethod
    def _is_netease_source(source):
        source = (source or '').lower()
        tokens = ('cloudmusic', 'netease', 'orpheus', 'neteasecloudmusic')
        return any(token in source for token in tokens)

    @staticmethod
    def _datetime_ms(value):
        if not value:
            return 0
        try:
            if getattr(value, 'year', 0) < 1970:
                return 0
            return int(value.timestamp() * 1000)
        except Exception:
            return 0

    @staticmethod
    def _history_artist_names(track):
        artists = track.get('artists') or track.get('ar') or []
        names = []
        for artist in artists:
            if isinstance(artist, dict):
                name = artist.get('name')
            else:
                name = str(artist)
            if name:
                names.append(name)
        return names

    @staticmethod
    def _same_media_track(title, artist, track):
        title_n = LyricSearchEngine._normalize(title)
        track_title_n = LyricSearchEngine._normalize(track.get('name', ''))
        if not title_n or not track_title_n:
            return False
        if title_n != track_title_n and title_n not in track_title_n and track_title_n not in title_n:
            return False
        artist_n = LyricSearchEngine._normalize(artist)
        if not artist_n:
            return True
        for name in NeteaseMediaSessionWorker._history_artist_names(track):
            name_n = LyricSearchEngine._normalize(name)
            if artist_n == name_n or artist_n in name_n or name_n in artist_n:
                return True
        return False

    def _find_webdb_path(self):
        if self._webdb_path and os.path.exists(self._webdb_path):
            return self._webdb_path
        local_app = os.environ.get('LOCALAPPDATA') or ''
        candidates = [
            os.path.join(local_app, 'NetEase', 'CloudMusic', 'Library', 'webdb.dat'),
            os.path.join(local_app, 'Netease', 'CloudMusic', 'Library', 'webdb.dat'),
        ]
        for path in candidates:
            if os.path.exists(path):
                self._webdb_path = path
                return path
        return None

    def _netease_history_progress(self, title, artist, playing, now_ms=None):
        path = self._find_webdb_path()
        if not path:
            return None
        if now_ms is None:
            now_ms = int(time.time() * 1000)
        try:
            import sqlite3
            conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True, timeout=0.5)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                'select playtime, id, jsonStr from historyTracks '
                'order by playtime desc limit 30'
            ).fetchall()
            conn.close()
        except Exception:
            return None

        for row in rows:
            try:
                track = json.loads(row['jsonStr'] or '{}')
            except Exception:
                continue
            if not self._same_media_track(title, artist, track):
                continue
            playtime = int(row['playtime'] or 0)
            duration_ms = int(track.get('duration') or 0)
            if playtime <= 0:
                continue
            if duration_ms > 0 and now_ms - playtime > duration_ms + 600000:
                continue

            identity = f"{row['id']}:{playtime}"
            if identity != self._history_identity:
                self._history_identity = identity
                self._history_paused_since_ms = None if playing else now_ms
                self._history_pause_accumulated_ms = 0
                self._history_position_ms = None

            if playing:
                if self._history_paused_since_ms is not None:
                    self._history_pause_accumulated_ms += max(0, now_ms - self._history_paused_since_ms)
                    self._history_paused_since_ms = None
                position_ms = now_ms - playtime - self._history_pause_accumulated_ms
            else:
                if self._history_paused_since_ms is None:
                    self._history_paused_since_ms = now_ms
                position_ms = self._history_paused_since_ms - playtime - self._history_pause_accumulated_ms

            position_ms = max(0, int(position_ms))
            if duration_ms > 0:
                if playing and position_ms > duration_ms:
                    position_ms %= duration_ms
                else:
                    position_ms = min(position_ms, duration_ms)
            self._history_position_ms = position_ms
            return {
                'position_ms': position_ms,
                'duration_ms': duration_ms,
                'song_id': str(row['id']),
                'position_source': 'historyTracks',
                'history_start_ms': playtime
            }
        return None

    def _netease_history_progress_by_id(self, song_id, playing=True, now_ms=None):
        if not song_id:
            return None
        path = self._find_webdb_path()
        if not path:
            return None
        if now_ms is None:
            now_ms = int(time.time() * 1000)
        try:
            import sqlite3
            conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True, timeout=0.5)
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                'select playtime, id, jsonStr from historyTracks where id = ?',
                (str(song_id),)
            ).fetchone()
            conn.close()
        except Exception:
            return None
        if not row:
            return None
        try:
            track = json.loads(row['jsonStr'] or '{}')
        except Exception:
            track = {}
        playtime = int(row['playtime'] or 0)
        duration_ms = int(track.get('duration') or 0)
        if playtime <= 0:
            return None
        if duration_ms > 0 and now_ms - playtime > duration_ms + 600000:
            return None

        identity = f"{row['id']}:{playtime}"
        if identity != self._history_identity:
            self._history_identity = identity
            self._history_paused_since_ms = None if playing else now_ms
            self._history_pause_accumulated_ms = 0
            self._history_position_ms = None

        if playing:
            if self._history_paused_since_ms is not None:
                self._history_pause_accumulated_ms += max(0, now_ms - self._history_paused_since_ms)
                self._history_paused_since_ms = None
            position_ms = now_ms - playtime - self._history_pause_accumulated_ms
        else:
            if self._history_paused_since_ms is None:
                self._history_paused_since_ms = now_ms
            position_ms = self._history_paused_since_ms - playtime - self._history_pause_accumulated_ms

        position_ms = max(0, int(position_ms))
        if duration_ms > 0:
            if playing and position_ms > duration_ms:
                position_ms %= duration_ms
            else:
                position_ms = min(position_ms, duration_ms)
        self._history_position_ms = position_ms
        return {
            'position_ms': position_ms,
            'duration_ms': duration_ms,
            'song_id': str(row['id']),
            'position_source': 'historyTracksById',
            'history_start_ms': playtime
        }

    def _close_memory_handle(self):
        if not self._memory_handle:
            return
        try:
            import ctypes
            ctypes.WinDLL('kernel32', use_last_error=True).CloseHandle(self._memory_handle)
        except Exception:
            pass
        self._memory_pid = None
        self._memory_handle = None
        self._memory_progress_addr = None

    @staticmethod
    def _memory_winapi():
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

        class MODULEENTRY32W(ctypes.Structure):
            _fields_ = [
                ('dwSize', wintypes.DWORD),
                ('th32ModuleID', wintypes.DWORD),
                ('th32ProcessID', wintypes.DWORD),
                ('GlblcntUsage', wintypes.DWORD),
                ('ProccntUsage', wintypes.DWORD),
                ('modBaseAddr', ctypes.c_void_p),
                ('modBaseSize', wintypes.DWORD),
                ('hModule', ctypes.c_void_p),
                ('szModule', wintypes.WCHAR * 256),
                ('szExePath', wintypes.WCHAR * 260),
            ]

        kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel32.Module32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
        kernel32.Module32FirstW.restype = wintypes.BOOL
        kernel32.Module32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
        kernel32.Module32NextW.restype = wintypes.BOOL
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.ReadProcessMemory.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)
        ]
        kernel32.ReadProcessMemory.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        return ctypes, wintypes, kernel32, MODULEENTRY32W

    @staticmethod
    def _find_pattern(data, pattern):
        limit = len(data) - len(pattern) + 1
        for idx in range(max(0, limit)):
            for offset, expected in enumerate(pattern):
                if expected is not None and data[idx + offset] != expected:
                    break
            else:
                return idx
        return -1

    def _cloudmusic_module(self, pid):
        ctypes, wintypes, kernel32, MODULEENTRY32W = self._memory_winapi()
        TH32CS_SNAPMODULE = 0x00000008
        TH32CS_SNAPMODULE32 = 0x00000010
        invalid_handle = ctypes.c_void_p(-1).value
        snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid)
        if snap == invalid_handle:
            return None
        try:
            module = MODULEENTRY32W()
            module.dwSize = ctypes.sizeof(module)
            ok = kernel32.Module32FirstW(snap, ctypes.byref(module))
            while ok:
                if (module.szModule or '').lower() == 'cloudmusic.dll':
                    return {
                        'base': int(module.modBaseAddr or 0),
                        'size': int(module.modBaseSize or 0),
                        'path': module.szExePath
                    }
                ok = kernel32.Module32NextW(snap, ctypes.byref(module))
        finally:
            kernel32.CloseHandle(snap)
        return None

    def _read_memory_double(self, handle, address):
        try:
            import ctypes
            import struct
            kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
            buf = (ctypes.c_ubyte * 8)()
            read = ctypes.c_size_t()
            ok = kernel32.ReadProcessMemory(
                handle, ctypes.c_void_p(address), buf, 8, ctypes.byref(read)
            )
            if not ok or read.value != 8:
                return None
            value = struct.unpack('<d', bytes(buf))[0]
            if not math.isfinite(value):
                return None
            return value
        except Exception:
            return None

    @staticmethod
    def _valid_memory_seconds(seconds, duration_ms=0):
        if seconds is None or seconds < 0:
            return False
        if duration_ms and seconds * 1000 > duration_ms + 10000:
            return False
        return seconds < 24 * 3600

    def _scan_memory_progress_source(self, duration_ms=0, now_ms=None):
        if now_ms is None:
            now_ms = int(time.time() * 1000)
        if now_ms - self._memory_scan_at_ms < 2500:
            return None
        self._memory_scan_at_ms = now_ms
        try:
            import psutil
            import struct
        except Exception:
            return None

        ctypes, wintypes, kernel32, MODULEENTRY32W = self._memory_winapi()
        PROCESS_QUERY_INFORMATION = 0x0400
        PROCESS_VM_READ = 0x0010
        pattern = [
            0xf2, 0x0f, 0x11, 0x3d,
            None, None, None, None,
            0xf2, 0x0f, 0x11, 0x35
        ]

        for process in psutil.process_iter(['pid', 'name']):
            if (process.info.get('name') or '').lower() != 'cloudmusic.exe':
                continue
            pid = process.info['pid']
            module = self._cloudmusic_module(pid)
            if not module or not module.get('path') or not os.path.exists(module['path']):
                continue
            try:
                with open(module['path'], 'rb') as f:
                    module_bytes = f.read()
            except Exception:
                continue
            idx = self._find_pattern(module_bytes, pattern)
            if idx < 0:
                continue
            relative = struct.unpack_from('<i', module_bytes, idx + 4)[0]
            progress_addr = module['base'] + idx + 8 + relative
            handle = kernel32.OpenProcess(
                PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid
            )
            if not handle:
                continue
            seconds = self._read_memory_double(handle, progress_addr)
            if self._valid_memory_seconds(seconds, duration_ms):
                self._close_memory_handle()
                self._memory_pid = pid
                self._memory_handle = handle
                self._memory_progress_addr = progress_addr
                return seconds
            kernel32.CloseHandle(handle)
        return None

    def _netease_memory_progress(self, duration_ms=0, now_ms=None):
        if now_ms is None:
            now_ms = int(time.time() * 1000)
        if self._memory_handle and self._memory_progress_addr:
            seconds = self._read_memory_double(self._memory_handle, self._memory_progress_addr)
            if self._valid_memory_seconds(seconds, duration_ms):
                return {
                    'position_ms': max(0, int(seconds * 1000)),
                    'position_source': 'cloudmusicMemory'
                }
        seconds = self._scan_memory_progress_source(duration_ms, now_ms)
        if self._valid_memory_seconds(seconds, duration_ms):
            return {
                'position_ms': max(0, int(seconds * 1000)),
                'position_source': 'cloudmusicMemory'
            }
        return None

    def _memory_progress_trust(self, position_ms, now_ms, smtc_playing):
        if position_ms is None:
            return False, bool(smtc_playing)

        previous_position = self._last_memory_position_ms
        previous_seen = self._last_memory_seen_ms
        trusted = False
        effective_playing = bool(smtc_playing)

        if previous_position is not None and previous_seen:
            delta_ms = position_ms - previous_position
            elapsed_ms = max(1, now_ms - previous_seen)
            moved_forward = delta_ms >= 250
            seeked = abs(delta_ms) >= 1500
            plausible_clock = moved_forward and delta_ms <= max(5000, elapsed_ms + 2500)

            if plausible_clock or seeked:
                self._memory_static_count = 0
                self._memory_dynamic_until_ms = now_ms + 3000
                self._memory_effective_playing = plausible_clock or bool(smtc_playing)
                trusted = True
            else:
                self._memory_static_count += 1
                trusted = (
                    now_ms <= self._memory_dynamic_until_ms and
                    (not smtc_playing or self._memory_static_count <= 2)
                )
                self._memory_effective_playing = bool(smtc_playing) and self._memory_static_count <= 2

            effective_playing = self._memory_effective_playing or (
                bool(smtc_playing) and trusted and self._memory_static_count <= 2
            )

        self._last_memory_position_ms = position_ms
        self._last_memory_seen_ms = now_ms
        return trusted, effective_playing

    async def _build_snapshot(self, manager, playback_status_cls):
        detector_snapshot = self._cloudmusic_detector_snapshot()
        sessions = list(manager.get_sessions() or [])
        session = None
        for candidate in sessions:
            if self._is_netease_source(candidate.source_app_user_model_id):
                session = candidate
                break
        if session is None:
            current = manager.get_current_session()
            if current and self._is_netease_source(current.source_app_user_model_id):
                session = current
        if session is None:
            if detector_snapshot:
                return detector_snapshot
            return {'available': False, 'reason': '未检测到网易云媒体会话'}

        props = await session.try_get_media_properties_async()
        timeline = session.get_timeline_properties()
        playback = session.get_playback_info()
        status = playback.playback_status if playback else None
        title = (props.title if props else '') or ''
        artist = (props.artist if props else '') or ''
        song_id = None
        duration_ms = self._td_ms(timeline.end_time) if timeline else 0
        position_ms = self._td_ms(timeline.position) if timeline else 0
        playing = status == playback_status_cls.PLAYING
        now_ms = int(time.time() * 1000)
        last_updated_ms = self._datetime_ms(getattr(timeline, 'last_updated_time', None)) if timeline else 0
        has_smtc_position = position_ms > 0 or (playing and duration_ms > 0 and last_updated_ms > 0)
        position_source = 'smtc' if has_smtc_position else 'none'

        if detector_snapshot:
            title = detector_snapshot.get('title') or title
            artist = detector_snapshot.get('artist') or artist
            song_id = detector_snapshot.get('song_id') or song_id
            position_ms = int(detector_snapshot.get('position_ms') or 0)
            duration_ms = int(detector_snapshot.get('duration_ms') or duration_ms or 0)
            playing = detector_snapshot.get('playing', playing)
            position_source = detector_snapshot.get('position_source') or 'cloudmusicElog'

        track_identity = f"{song_id or title}\0{artist}"
        if track_identity != self._memory_track_identity:
            self._memory_track_identity = track_identity
            self._reset_memory_progress_state()
            self._reset_session_clock(track_identity, now_ms, 0, playing)
        if timeline and position_source == 'smtc' and playing:
            if last_updated_ms:
                position_ms += max(0, now_ms - last_updated_ms)
                if duration_ms > 0:
                    position_ms = min(position_ms, duration_ms)

        if title and (position_source == 'none' or duration_ms == 0):
            history_progress = (
                self._netease_history_progress_by_id(song_id, playing, now_ms)
                if song_id else
                self._netease_history_progress(title, artist, playing, now_ms)
            )
            if history_progress:
                song_id = history_progress.get('song_id') or song_id
                if position_source == 'none':
                    position_ms = history_progress['position_ms']
                    position_source = history_progress['position_source']
                if history_progress.get('duration_ms'):
                    duration_ms = history_progress['duration_ms']

        if title:
            if position_source == 'none':
                session_progress = self._session_clock_progress(playing, duration_ms, now_ms)
                position_ms = session_progress['position_ms']
                position_source = session_progress['position_source']
            else:
                self._sync_session_clock(position_ms, now_ms, playing)

        if title:
            memory_progress = self._netease_memory_progress(duration_ms, now_ms)
            if memory_progress:
                memory_position_ms = memory_progress['position_ms']
                if duration_ms > 0:
                    memory_position_ms = min(memory_position_ms, duration_ms)
                memory_trusted, memory_playing = self._memory_progress_trust(
                    memory_position_ms, now_ms, playing)
                if memory_trusted and position_source != 'cloudmusicElog':
                    position_ms = memory_position_ms
                    position_source = memory_progress['position_source']
                    playing = bool(memory_playing)
                    self._sync_session_clock(position_ms, now_ms, playing)

        return {
            'available': bool(title),
            'source_app': session.source_app_user_model_id,
            'title': title,
            'artist': artist,
            'song_id': song_id,
            'position_ms': position_ms,
            'duration_ms': duration_ms,
            'playing': playing,
            'position_source': position_source,
            'status': int(status) if status is not None else None,
            'reason': '' if title else '网易云媒体会话缺少标题'
        }

    async def _run_async(self):
        self._start_cloudmusic_detector()
        manager = None
        try:
            from winsdk.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager,
                GlobalSystemMediaTransportControlsSessionPlaybackStatus
            )
            manager = await GlobalSystemMediaTransportControlsSessionManager.request_async()
        except Exception as e:
            self.error.emit(f"媒体会话初始化失败：{e}")

        while self._running:
            try:
                if manager:
                    snapshot = await self._build_snapshot(
                        manager, GlobalSystemMediaTransportControlsSessionPlaybackStatus)
                else:
                    snapshot = self._cloudmusic_detector_snapshot() or {
                        'available': False,
                        'reason': self._cloudmusic_detector_error or '未检测到网易云播放状态'
                    }
                self.snapshot_ready.emit(snapshot)
            except Exception as e:
                self.snapshot_ready.emit({'available': False, 'reason': f'媒体会话读取失败：{e}'})
            await asyncio.sleep(self.interval_ms / 1000)

    def run(self):
        try:
            asyncio.run(self._run_async())
        except Exception as e:
            self.error.emit(f"媒体会话线程异常：{e}")

# ==================== 抓取器 ====================
class LyricFetcher:
    @staticmethod
    def get_player_pid(player_name=None, players=None):
        import psutil
        if players is None:
            players = DEFAULT_PLAYERS
        if player_name and player_name in players:
            proc_name = players[player_name]["process"]
        else:
            return None
        for proc in psutil.process_iter(['pid', 'name']):
            if proc.info['name'] == proc_name:
                return proc.info['pid']
        return None

    @staticmethod
    def get_song_from_title(pid, player_name=None, players=None):
        if players is None:
            players = DEFAULT_PLAYERS
        pattern_str = r'^(.+?)\s*-\s*(.+)$'
        swap = False
        if player_name and player_name in players:
            pattern_str = players[player_name].get("pattern", pattern_str)
            swap = players[player_name].get("swap", False)
        pattern = re.compile(pattern_str)
        result = []
        def callback(hwnd, _):
            _, window_pid = win32process.GetWindowThreadProcessId(hwnd)
            if window_pid == pid:
                title = win32gui.GetWindowText(hwnd)
                visible = win32gui.IsWindowVisible(hwnd)
                if visible and title:
                    result.append(title)
        win32gui.EnumWindows(callback, None)
        for title in result:
            print(f"DEBUG 标题: {title}")
            match = pattern.match(title)
            if match:
                groups = match.groups()
                if len(groups) >= 2:
                    if swap:
                        return groups[1].strip(), groups[0].strip()
                    return groups[0].strip(), groups[1].strip()
                elif len(groups) == 1:
                    return groups[0].strip(), ""
        return None, None
    

    @staticmethod
    def fetch_and_set(panel, song=None, artist=None, position_ms=None,
                      duration_ms=None, song_id=None, auto=False, force=False):
        panel.status.setText("状态：正在获取当前播放...")
        QApplication.processEvents()
        source = panel.source_combo.currentText()
        snapshot = getattr(panel, 'media_snapshot', {}) or {}
        if source == "网易云" and snapshot.get('available'):
            song_id = snapshot.get('song_id') or song_id
            position_ms = snapshot.get('position_ms', position_ms)
            duration_ms = snapshot.get('duration_ms', duration_ms)
            if not song:
                song = snapshot.get('title') or ''
                artist = snapshot.get('artist') or ''

        if not song:
            player_name = panel.player_combo.currentText()
            players = panel.players
            print(f"DEBUG: 播放器={player_name}, 配置={players.get(player_name)}")
            pid = LyricFetcher.get_player_pid(player_name, players)
            print(f"DEBUG: PID={pid}")
            if pid:
                song, artist = LyricFetcher.get_song_from_title(pid, player_name, players)

        if not song:
            if auto:
                panel.status.setText("状态：未检测到当前歌曲，继续监听...")
                return
            text, ok = QInputDialog.getText(
                panel, "手动输入",
                "未能自动获取歌曲信息\n请输入 歌名 - 歌手：",
                text="歌名 - 歌手"
            )
            if ok and text.strip():
                parts = text.strip().split(' - ', 1)
                if len(parts) == 2:
                    song, artist = parts[0].strip(), parts[1].strip()
                else:
                    song = parts[0].strip()
                    artist = ""
            else:
                panel.status.setText("状态：已取消")
                return
        panel.begin_lyric_fetch(
            song, artist or '', auto=auto,
            position_ms=position_ms, duration_ms=duration_ms,
            song_id=song_id, force=force
        )

# ==================== 默认预设 ====================
DEFAULT_PRESETS = {
    "通用": {'text': '#fffeef', 'stroke': '#d8a523', 'glow': '#d8a523'},
    "心碎": {'text': '#b223cb', 'stroke': '#991eaf', 'glow': '#b223cb'},
    "指令": {'text': '#00ffff', 'stroke': '#00aaff', 'glow': '#00aaff'}
}

# ==================== 配置读写 ====================
def load_all_config():
    if not os.path.exists(CONFIG_FILE):
        return {'settings': {}, 'presets': dict(DEFAULT_PRESETS), 'players': dict(DEFAULT_PLAYERS)}
    with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
        data = json.load(f)
    for key in ['presets', 'players', 'settings']:
        if key not in data:
            data[key] = {}
    if not data['presets']:
        data['presets'] = dict(DEFAULT_PRESETS)
    if not data['players']:
        data['players'] = dict(DEFAULT_PLAYERS)
    return data

def save_all_config(panel, presets, players):
    data = {
        'settings': {
            'text_color': panel.current_color.name(),
            'stroke_color': panel.current_stroke_color.name(),
            'glow_color': panel.current_glow_color.name(),
            'glow_enabled': panel.glow_check.isChecked(),
            'glow_size': panel.glow_size_slider.value(),
            'glow_alpha': panel.glow_alpha_slider.value(),
            'loop': panel.loop_check.isChecked(),
            'trans_only': panel.lyric_mode_combo.currentData() == 'translation',
            'lyric_mode': panel.lyric_mode_combo.currentData(),
            'mode': panel.mode_combo.currentData(),
            'font_family': panel.font_combo.currentFont().family(),
            'font_size': panel.font_size.value(),
            'stroke_width': panel.stroke_spin.value(),
            'spacing': panel.spacing_spin.value(),
            'shake_intensity': panel.shake_intensity_slider.value(),
            'shake_speed': panel.shake_speed_slider.value(),
            'fade_speed': panel.fade_speed_slider.value(),
            'rise_speed': panel.rise_speed_slider.value(),
            'margin_time': panel.margin_spin.value(),
            'max_interval': panel.max_interval_spin.value(),
            'max_duration': panel.max_duration_spin.value(),
            'angle_min': panel.angle_min.value(),
            'angle_max': panel.angle_max.value(),
            'player': panel.player_combo.currentText(),
            'source': panel.source_combo.currentText(),
            'delay': panel.delay_combo.currentIndex(),
            'perspective_enabled': panel.perspective_check.isChecked(),
            'persp_x_strength': panel.persp_x_slider.value(),
            'persp_y_strength': panel.persp_y_slider.value(),
            'persp_compensation': panel.persp_comp_slider.value(),
            'pos_x_min': panel.pos_x_min_s.value(),
            'pos_x_max': panel.pos_x_max_s.value(),
            'pos_y_min': panel.pos_y_min_s.value(),
            'pos_y_max': panel.pos_y_max_s.value(),
            'auto_switch': panel.auto_switch_check.isChecked(),
            'close_action': panel.close_action,
        },
        'presets': presets,
        'players': players
    }
    with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

# ==================== 解析 LRC ====================
def format_lrc_time(ms):
    ms = max(0, int(ms))
    minutes = ms // 60000
    seconds = (ms % 60000) / 1000
    return f"{minutes:02d}:{seconds:05.2f}"


def normalize_lyric_lines(text):
    if text is None:
        return []
    if isinstance(text, (list, tuple)):
        raw_lines = []
        for item in text:
            raw_lines.extend(str(item).splitlines())
    else:
        raw_lines = str(text).splitlines()
    return [line.strip() for line in raw_lines if line and line.strip()]


def parse_lrc_entries(lrc_text):
    result = []
    if not lrc_text:
        return result
    tag_pattern = re.compile(r'\[(\d+):(\d+(?:\.\d+)?)\]')
    for raw_line in str(lrc_text).splitlines():
        line = raw_line.strip()
        matches = list(tag_pattern.finditer(line))
        if not matches:
            continue
        text = line[matches[-1].end():].strip()
        if not text or text.startswith('by:'):
            continue
        for match in matches:
            minutes = int(match.group(1))
            seconds = float(match.group(2))
            result.append((int((minutes * 60 + seconds) * 1000), text))
    result.sort(key=lambda item: item[0])
    return result


def parse_lrc(lrc_text):
    grouped = {}
    for ms, text in parse_lrc_entries(lrc_text):
        grouped.setdefault(ms, [])
        if text not in grouped[ms]:
            grouped[ms].append(text)
    return [(ms, grouped[ms]) for ms in sorted(grouped)]


def _entry_map(lrc_text):
    result = {}
    for ms, text in parse_lrc_entries(lrc_text):
        if ms not in result and text:
            result[ms] = text
    return result


def build_display_lrc(lrc_text, tlyric_text, lyric_mode='original'):
    original = _entry_map(lrc_text)
    translated = _entry_map(tlyric_text)
    times = sorted(set(original) | set(translated))
    output = []
    for ms in times:
        orig = original.get(ms, '')
        trans = translated.get(ms, '')
        if lyric_mode == 'translation':
            lines = [trans or orig]
        elif lyric_mode == 'bilingual':
            lines = [orig] if orig else []
            if trans and trans != orig:
                lines.append(trans)
        elif lyric_mode == 'smart':
            lines = [trans or orig]
        else:
            lines = [orig or trans]
        for line in normalize_lyric_lines(lines):
            output.append(f"[{format_lrc_time(ms)}]{line}")
    return "\n".join(output)


def make_title_artist_key(title, artist):
    return f"{LyricSearchEngine._normalize(title)}|{LyricSearchEngine._normalize(artist)}"


def make_track_key(title, artist, song_id=None):
    if LyricSearchEngine._valid_song_id(song_id):
        return f"id:{str(song_id).strip()}"
    return make_title_artist_key(title, artist)

# ==================== 绘制工具 ====================
def make_char_shakes(lines):
    return [[{'x': 0, 'y': 0, 'target_x': 0, 'target_y': 0} for _ in line] for line in lines]


def update_char_shakes(char_shakes, intensity):
    for line in char_shakes:
        for shake in line:
            shake['target_x'] = random.randint(-intensity, intensity)
            shake['target_y'] = random.randint(-intensity, intensity)
            shake['x'] += (shake['target_x'] - shake['x']) * 0.3
            shake['y'] += (shake['target_y'] - shake['y']) * 0.3


def clamp_value(value, minimum, maximum):
    if minimum > maximum:
        return value
    return max(minimum, min(maximum, value))


def lyric_text_width(text, font_metrics, spacing):
    if not text:
        return 0
    return sum(font_metrics.horizontalAdvance(ch) for ch in text) + max(0, len(text) - 1) * spacing


def wrap_lyric_line_to_width(line, font_metrics, spacing, max_width):
    line = str(line).strip()
    if not line:
        return []
    if max_width <= 0 or lyric_text_width(line, font_metrics, spacing) <= max_width:
        return [line]

    wrapped = []
    current = ""
    last_space = -1
    index = 0
    while index < len(line):
        ch = line[index]
        candidate = current + ch
        if not current or lyric_text_width(candidate, font_metrics, spacing) <= max_width:
            current = candidate
            if ch.isspace():
                last_space = len(current) - 1
            index += 1
            continue

        if last_space > 0:
            segment = current[:last_space].strip()
            remainder = current[last_space + 1:].lstrip()
            if segment:
                wrapped.append(segment)
            current = remainder
        else:
            segment = current.strip()
            if segment:
                wrapped.append(segment)
            current = ""
        last_space = -1

    if current.strip():
        wrapped.append(current.strip())
    return wrapped or [line]


def wrap_lyric_lines_to_width(lines, font, spacing, max_width):
    font_metrics = QFontMetrics(QFont(font))
    wrapped = []
    for line in normalize_lyric_lines(lines):
        wrapped.extend(wrap_lyric_line_to_width(line, font_metrics, spacing, max_width))
    return wrapped


def lyric_block_bounds(lines, font, angle, spacing, stroke_width=0,
                       glow=False, glow_size=0, shake_intensity=0):
    lines = normalize_lyric_lines(lines)
    if not lines:
        return QRectF(0, 0, 0, 0)

    font = QFont(font)
    fm = QFontMetrics(font)
    th = fm.height()
    line_gap = th * 1.25
    angle_rad = math.radians(angle)
    path = QPainterPath()

    for line_idx, line in enumerate(lines):
        cursor = 0
        base_y = line_idx * line_gap
        for ch in line:
            ox = cursor * math.cos(angle_rad)
            oy = base_y + cursor * math.sin(angle_rad)
            path.addText(ox, oy + th / 3, font, ch)
            cursor += fm.horizontalAdvance(ch) + spacing

    pad = max(8, int(stroke_width * 4))
    if glow:
        pad += int(glow_size)
    pad += int(shake_intensity) + 6
    return path.boundingRect().adjusted(-pad, -pad, pad, pad)


def total_line_chars(lines):
    return sum(len(line) for line in lines)


def visible_lines_for_index(lines, char_index):
    remaining = max(0, char_index)
    visible = []
    for line in lines:
        take = min(len(line), remaining)
        visible.append(line[:take])
        remaining -= take
    return visible


def draw_lyric_lines(painter, lines, char_shakes, font, angle, color, stroke_color,
                     stroke_width, mode, spacing, glow, glow_color, glow_size,
                     glow_alpha, alpha=255):
    lines = normalize_lyric_lines(lines)
    if not lines:
        return
    font = QFont(font)
    fm = QFontMetrics(font)
    th = fm.height()
    line_gap = th * 1.25
    angle_rad = math.radians(angle)
    shadow_c = QColor(stroke_color)
    shadow_c.setAlpha(alpha)
    text_c = QColor(color)
    text_c.setAlpha(alpha)

    for line_idx, line in enumerate(lines):
        cursor = 0
        base_y = line_idx * line_gap
        shakes = char_shakes[line_idx] if line_idx < len(char_shakes) else []
        for char_idx, ch in enumerate(line):
            shake = shakes[char_idx] if char_idx < len(shakes) else {'x': 0, 'y': 0}
            sx = shake.get('x', 0)
            sy = shake.get('y', 0)
            cw = fm.horizontalAdvance(ch)
            ox = cursor * math.cos(angle_rad)
            oy = base_y + cursor * math.sin(angle_rad)
            if glow:
                glow_c = QColor(glow_color)
                glow_c.setAlpha(int(alpha * glow_alpha / 255))
                path_glow = QPainterPath()
                path_glow.addText(ox + sx, oy + sy + th / 3, font, ch)
                painter.setPen(QPen(glow_c, glow_size))
                painter.setBrush(Qt.NoBrush)
                painter.drawPath(path_glow)

            if mode == 'chinese':
                path_shadow = QPainterPath()
                path_shadow.addText(ox + sx + 3, oy + sy + 3 + th / 3, font, ch)
                painter.setPen(Qt.NoPen)
                painter.setBrush(shadow_c)
                painter.drawPath(path_shadow)

                path_text = QPainterPath()
                path_text.addText(ox + sx, oy + sy + th / 3, font, ch)
                painter.setPen(Qt.NoPen)
                painter.setBrush(text_c)
                painter.drawPath(path_text)
            else:
                fill_c = QColor(text_c)
                if alpha < 255:
                    fill_c.setAlpha(max(0, alpha - 150))
                path = QPainterPath()
                path.addText(ox + sx, oy + sy + th / 3, font, ch)
                painter.setPen(QPen(shadow_c, stroke_width * 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                painter.setBrush(fill_c)
                painter.drawPath(path)
            cursor += cw + spacing


# ==================== 上一句残留 ====================
class FadingLine:
    def __init__(self, text, font, x, y, angle, color, stroke_color,
                 stroke_width, mode, spacing, shake_intensity, fade_speed, rise_speed,
                 glow, glow_color, glow_size, glow_alpha, persp_transform=None):
        self.lines = normalize_lyric_lines(text)
        self.font = font
        self.x = x
        self.y = y
        self.angle = angle
        self.color = QColor(color)
        self.stroke_color = QColor(stroke_color)
        self.stroke_width = stroke_width
        self.mode = mode
        self.spacing = spacing
        self.shake_intensity = shake_intensity
        self.fade_speed = fade_speed
        self.rise_speed = rise_speed
        self.glow = glow
        self.glow_color = QColor(glow_color)
        self.glow_size = glow_size
        self.glow_alpha = glow_alpha
        if persp_transform is None or isinstance(persp_transform, int):
            self.persp_transform = QTransform()
        else:
            self.persp_transform = persp_transform
        self.alpha = 255
        self.char_shakes = make_char_shakes(self.lines)

    def update(self):
        self.alpha = max(0, self.alpha - self.fade_speed)
        self.y -= self.rise_speed
        update_char_shakes(self.char_shakes, self.shake_intensity)
        return self.alpha > 0

    def draw(self, painter):
        if self.alpha <= 0 or not self.lines:
            return
        painter.save()
        if self.persp_transform and not self.persp_transform.isIdentity():
            painter.setTransform(self.persp_transform, True)
        painter.translate(self.x, self.y)
        draw_lyric_lines(
            painter, self.lines, self.char_shakes, self.font, self.angle,
            self.color, self.stroke_color, self.stroke_width, self.mode,
            self.spacing, self.glow, self.glow_color, self.glow_size,
            self.glow_alpha, self.alpha
        )
        painter.restore()

# ==================== 歌词悬浮窗 ====================
class LyricWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("歌词悬浮窗")
        self.setWindowIcon(app_icon())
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
        self.font = QFont("Microsoft YaHei", 28, QFont.Bold)
        self.text_color = QColor("#fffeef"); self.stroke_color = QColor("#d8a523")
        self.stroke_width = 0.5; self.angle_min = -10; self.angle_max = 10
        self.margin_time = 4000; self.max_interval = 16000; self.max_duration = 5000
        self.mode = 'chinese'; self.spacing = 5.0
        self.shake_intensity = 2; self.shake_speed = 143
        self.fade_speed = 12; self.rise_speed = 1
        self.glow = True; self.glow_color = QColor("#d8a523")
        self.glow_size = 4; self.glow_alpha = 82
        self.loop = True; self.song_duration = 0; self.start_delay = 0
        self.full_text = ""; self.full_lines = []; self.char_index = 0
        self.x = 500; self.y = 300; self.angle = 0
        self.char_timer = QTimer(self); self.char_timer.timeout.connect(self.show_next_char)
        self.shake_timer = QTimer(self); self.shake_timer.timeout.connect(self.update_shake)
        self.lyric_timeline = []; self.current_line = 0
        self.line_timer = QTimer(self); self.line_timer.timeout.connect(self.check_lyric_time)
        self.start_time = 0; self.char_shakes = []
        self.use_external_sync = False
        self.external_position_ms = None
        self.external_playing = True
        self.last_external_position_ms = None
        self.last_external_duration_ms = 0
        self.last_external_seen_at_ms = 0
        self.external_stall_count = 0
        self.fading_lines = []
        self.fade_timer = QTimer(self); self.fade_timer.timeout.connect(self.update_fading)
        self.fade_timer.start(30)
        self.perspective_enabled = True
        self.persp_x_strength = 0.00005
        self.persp_y_strength = 0.0003
        self.persp_compensation = 0.03
        self.persp_transform = QTransform()
        self.screen_w = screen.width() if screen is not None else self.width()
        self.screen_h = screen.height() if screen is not None else self.height()
        self.pos_x_min = 0
        self.pos_x_max = 100
        self.pos_y_min = 0
        self.pos_y_max = 100
        self.auto_switch_enabled = False    # 是否启用自动切换
        self.auto_switch_delay = 1          # 播完后等待秒数
        self.auto_switch_callback = None    # 回调：通知控制面板获取歌词
        self._skip_seconds = 0              # 新歌词需要跳过的秒数
        self._song_finished = False         # 是否已触发结束等待
        self._song_end_time = 0             # 歌曲结束的时间点


    def showEvent(self, event):
        super().showEvent(event)
        disable_windows_dwm_shadow(self)


    def _max_display_line_width(self):
        usable_width = max(1, self.width() - LYRIC_SAFE_MARGIN_PX * 2)
        target_width = min(
            usable_width,
            int(self.width() * LYRIC_MAX_LINE_WIDTH_RATIO),
            LYRIC_MAX_LINE_WIDTH_PX,
        )
        if usable_width >= LYRIC_MIN_LINE_WIDTH_PX:
            return max(LYRIC_MIN_LINE_WIDTH_PX, target_width)
        return usable_width

    def _wrap_display_lines(self, lines):
        return wrap_lyric_lines_to_width(
            lines, self.font, self.spacing, self._max_display_line_width()
        )

    def init_char_shakes(self):
        self.char_shakes = make_char_shakes(self.full_lines)

    def _set_current_lines(self, lines):
        self.full_lines = self._wrap_display_lines(lines)
        self.full_text = "\n".join(self.full_lines)
        self.init_char_shakes()

    def _current_total_chars(self):
        return total_line_chars(self.full_lines)

    def start_lyric(self, text, font, color, stroke_color, stroke_width,
                    angle_min, angle_max, margin_time, max_interval, max_duration,
                    mode, spacing, shake_intensity, shake_speed,
                    fade_speed, rise_speed, glow, glow_color, glow_size, glow_alpha,
                    start_delay=0, start_position_ms=None, external_sync=False):
        self.start_delay = start_delay
        if self.start_delay > 0:
            self.full_text = ""; self.full_lines = []; self.char_index = 0
            self.lyric_timeline = []; self.update()
            QTimer.singleShot(int(self.start_delay * 1000),
                lambda: self._actually_start(text, font, color, stroke_color, stroke_width,
                    angle_min, angle_max, margin_time, max_interval, max_duration,
                    mode, spacing, shake_intensity, shake_speed,
                    fade_speed, rise_speed, glow, glow_color, glow_size, glow_alpha,
                    start_position_ms, external_sync))
            return
        self._actually_start(text, font, color, stroke_color, stroke_width,
            angle_min, angle_max, margin_time, max_interval, max_duration,
            mode, spacing, shake_intensity, shake_speed,
            fade_speed, rise_speed, glow, glow_color, glow_size, glow_alpha,
            start_position_ms, external_sync)

    def _actually_start(self, text, font, color, stroke_color, stroke_width,
                        angle_min, angle_max, margin_time, max_interval, max_duration,
                        mode, spacing, shake_intensity, shake_speed,
                        fade_speed, rise_speed, glow, glow_color, glow_size, glow_alpha,
                        start_position_ms=None, external_sync=False):
        self.font = font
        self.text_color = color
        self.stroke_color = stroke_color
        self.stroke_width = stroke_width
        self.angle_min = angle_min
        self.angle_max = angle_max
        self.margin_time = margin_time
        self.max_interval = max_interval
        self.max_duration = max_duration
        self.mode = mode
        self.spacing = spacing
        self.shake_intensity = shake_intensity
        self.shake_speed = shake_speed
        self.fade_speed = fade_speed
        self.rise_speed = rise_speed
        self.glow = glow
        self.glow_color = glow_color
        self.glow_size = glow_size
        self.glow_alpha = glow_alpha
        self.use_external_sync = external_sync
        self.external_position_ms = max(0, int(start_position_ms)) if start_position_ms is not None else None
        self.external_playing = True
        self.last_external_position_ms = self.external_position_ms
        self.last_external_duration_ms = 0
        self.last_external_seen_at_ms = time.time() * 1000 if self.external_position_ms is not None else 0
        self.external_stall_count = 0

        self.lyric_timeline = parse_lrc(text)
        self.fading_lines = []

        # 自动切换：跳过前 x 秒的歌词
        if self._skip_seconds > 0 and self.lyric_timeline:
            skip_ms = self._skip_seconds * 1000
            for i, (t, txt) in enumerate(self.lyric_timeline):
                if t >= skip_ms:
                    self.lyric_timeline = self.lyric_timeline[i:]
                    break

        if not self.lyric_timeline:
            self._set_current_lines(text)
            self.char_index = 0
            self.place_randomly()
            self.char_timer.start(50)
            self.shake_timer.start(self.shake_speed)
            return

        self.current_line = 0
        self.char_index = 0
        self._set_current_lines([])
        self.update()

        if start_position_ms is not None:
            self.start_time = time.time() * 1000 - start_position_ms
            self.seek_to_position(start_position_ms, force=True)
        elif self._skip_seconds > 0:
            real_elapsed = time.time() - self._song_end_time
            self.start_time = time.time() * 1000 - real_elapsed * 1000
            self._skip_seconds = 0
        else:
            self.start_time = 0

        self.line_timer.start(50)

    def _line_char_speed(self, line_index):
        if line_index + 1 < len(self.lyric_timeline):
            next_time = self.lyric_timeline[line_index + 1][0]
            current_time = self.lyric_timeline[line_index][0]
            interval = next_time - current_time
            if interval > self.max_interval:
                interval = self.max_duration
            else:
                interval = max(10, interval - self.margin_time)
        else:
            interval = self.max_duration
        char_count = max(1, total_line_chars(self.lyric_timeline[line_index][1]))
        return max(10, int(interval / char_count))

    def _position_from_start_time(self, now_ms=None):
        if self.start_time == 0:
            return self.external_position_ms if self.external_position_ms is not None else 0
        if now_ms is None:
            now_ms = time.time() * 1000
        return max(0, int(now_ms - self.start_time))

    def _should_run_char_timer(self, position_ms=None):
        return self.external_playing and not (self.use_external_sync and position_ms is not None)

    def _start_line(self, line_index, position_ms=None, force=False):
        if line_index < 0 or line_index >= len(self.lyric_timeline):
            return
        active_index = self.current_line - 1
        speed = self._line_char_speed(line_index)
        if active_index == line_index:
            if position_ms is not None:
                elapsed_in_line = max(0, position_ms - self.lyric_timeline[line_index][0])
                self.char_index = min(self._current_total_chars(), int(elapsed_in_line / speed))
                if self._should_run_char_timer(position_ms) and self.char_index < self._current_total_chars():
                    self.char_timer.start(speed)
                else:
                    self.char_timer.stop()
                self.update()
            return
        if self.full_lines and self.char_index > 0:
            fading = FadingLine(self.full_lines, self.font, self.x, self.y, self.angle,
                self.text_color, self.stroke_color, self.stroke_width,
                self.mode, self.spacing, self.shake_intensity,
                self.fade_speed, self.rise_speed,
                self.glow, self.glow_color, self.glow_size, self.glow_alpha,
                self.persp_transform)
            self.fading_lines.append(fading)
        self._set_current_lines(self.lyric_timeline[line_index][1])
        self.place_randomly()
        if position_ms is None:
            self.char_index = 0
        else:
            elapsed_in_line = max(0, position_ms - self.lyric_timeline[line_index][0])
            self.char_index = min(self._current_total_chars(), int(elapsed_in_line / speed))
        self.current_line = line_index + 1
        if self._should_run_char_timer(position_ms) and self.char_index < self._current_total_chars():
            self.char_timer.start(speed)
        else:
            self.char_timer.stop()
        self.shake_timer.start(self.shake_speed)
        self.update()

    def seek_to_position(self, position_ms, force=False):
        if not self.lyric_timeline:
            return
        line_index = -1
        for idx, (line_time, _) in enumerate(self.lyric_timeline):
            if line_time <= position_ms:
                line_index = idx
            else:
                break
        if line_index < 0:
            self.current_line = 0
            self.char_index = 0
            self._set_current_lines([])
            self.update()
            return
        self._start_line(line_index, position_ms=position_ms, force=force)

    def set_external_position(self, position_ms, playing=True, duration_ms=0, force=False):
        if position_ms is None:
            return
        now_ms = time.time() * 1000
        try:
            position_ms = max(0, int(position_ms))
        except (TypeError, ValueError):
            return
        try:
            duration_ms = max(0, int(duration_ms or 0))
        except (TypeError, ValueError):
            duration_ms = 0

        previous_position = self.last_external_position_ms
        inferred_position = self._position_from_start_time(now_ms)
        stalled_position = (
            bool(playing) and previous_position is not None and
            abs(position_ms - previous_position) < 250
        )
        if stalled_position:
            self.external_stall_count += 1
        else:
            self.external_stall_count = 0

        self.use_external_sync = True
        self.external_position_ms = position_ms
        self.external_playing = bool(playing)
        if duration_ms:
            self.song_duration = duration_ms
        self.last_external_position_ms = position_ms
        self.last_external_duration_ms = duration_ms
        self.last_external_seen_at_ms = now_ms

        # Some NetEase sessions expose title/status but keep timeline at 0/0.
        # Treat that as missing progress once local playback has already moved.
        invalid_zero_timeline = (
            self.external_playing and position_ms == 0 and duration_ms == 0 and
            previous_position is not None and inferred_position > 800
        )
        if invalid_zero_timeline and not force:
            return

        # If the reported position is unchanged while playing, keep the local
        # clock running instead of repeatedly rewinding the visible characters.
        if stalled_position and inferred_position >= position_ms and not force:
            return

        self.start_time = now_ms - position_ms
        if not self.external_playing:
            self.char_timer.stop()
        self.seek_to_position(position_ms, force=force)
    def compute_perspective(self):
        if not self.perspective_enabled:
            self.persp_transform = QTransform()
            return
        rel_x = (self.x - self.screen_w / 2) / (self.screen_w / 2)
        rel_y = (self.y - self.screen_h / 2) / (self.screen_h / 2)
        persp_x = self.persp_x_strength * rel_x
        persp_y = self.persp_y_strength * rel_y
        scale_x = 1.0 + self.persp_compensation * max(0, rel_x)
        self.persp_transform = QTransform()
        self.persp_transform.setMatrix(scale_x, 0, persp_x,
                                       0, 1, persp_y,
                                       0, 0, 1)

    def _lyric_bounds(self):
        return lyric_block_bounds(
            self.full_lines, self.font, self.angle, self.spacing,
            self.stroke_width, self.glow, self.glow_size, self.shake_intensity
        )

    def _bounded_origin(self, block_min, block_max, range_min, range_max, canvas_size):
        range_min, range_max = sorted((range_min, range_max))
        block_size = max(0, block_max - block_min)
        overflow = min(
            LYRIC_ALLOWED_OVERFLOW_PX,
            max(24, int(block_size * LYRIC_ALLOWED_OVERFLOW_RATIO)),
        )
        fit_min = -block_min - overflow
        fit_max = canvas_size - block_max + overflow

        if fit_min > fit_max:
            centered = canvas_size / 2 - (block_min + block_max) / 2
            return int(round(centered))

        target_min = max(range_min, fit_min)
        target_max = min(range_max, fit_max)
        if target_min <= target_max:
            lo = int(math.ceil(target_min))
            hi = int(math.floor(target_max))
            if lo <= hi:
                return random.randint(lo, hi)
            return int(round((target_min + target_max) / 2))

        preferred = random.randint(int(range_min), int(range_max)) if range_min <= range_max else range_min
        return int(round(clamp_value(preferred, fit_min, fit_max)))

    def place_randomly(self):
        sw = self.width()
        sh = self.height()
        self.angle = random.randint(self.angle_min, self.angle_max)
        bounds = self._lyric_bounds()
        px_min, px_max = sorted((self.pos_x_min, self.pos_x_max))
        py_min, py_max = sorted((self.pos_y_min, self.pos_y_max))
        x_min = int(sw * px_min / 100)
        x_max = int(sw * px_max / 100)
        y_min = int(sh * py_min / 100)
        y_max = int(sh * py_max / 100)
        self.x = self._bounded_origin(bounds.left(), bounds.right(), x_min, x_max, sw)
        self.y = self._bounded_origin(bounds.top(), bounds.bottom(), y_min, y_max, sh)
        self.compute_perspective()

    def check_lyric_time(self):
        if self.use_external_sync and self.external_position_ms is not None:
            if not self.external_playing:
                return
            if self.start_time == 0:
                self.start_time = time.time() * 1000 - self.external_position_ms
            self.seek_to_position(self._position_from_start_time())
            return
        if self.start_time == 0:
            self.start_time = time.time() * 1000
        elapsed = time.time() * 1000 - self.start_time
        while (self.current_line < len(self.lyric_timeline) and
               self.lyric_timeline[self.current_line][0] <= elapsed):
            self._start_line(self.current_line, position_ms=None, force=True)
        if self.current_line >= len(self.lyric_timeline):
            elapsed_total = time.time() * 1000 - self.start_time

            # 歌曲结束后的等待检测
            if self._song_finished and self.auto_switch_enabled:
                waited = time.time() - self._song_end_time
                if waited >= self.auto_switch_delay:
                    self._skip_seconds = self.auto_switch_delay
                    self._song_finished = False
                    if self.auto_switch_callback:
                        self.auto_switch_callback()
                    self._skip_seconds = 0

            # 单曲循环
            if self.loop and self.song_duration > 0:
                if elapsed_total >= self.song_duration:
                    self.current_line = 0
                    self.char_index = 0
                    self._set_current_lines([])
                    self.start_time = time.time() * 1000
                    self.fading_lines = []
                    self.update()

            # 自动切换
            elif self.auto_switch_enabled and self.song_duration > 0:
                if elapsed_total >= self.song_duration and not self._song_finished:
                    self._song_finished = True
                    self._song_end_time = time.time()
                    self.start_time = time.time() * 1000
                    self.current_line = 0
                    self.char_index = 0
                    self._set_current_lines([])
                    self.lyric_timeline = []
                    print(f"歌曲实际播完，等待 {self.auto_switch_delay} 秒...")

            # 都不开，停止
            elif not self.loop and not self.auto_switch_enabled:
                self.line_timer.stop()
            

    def show_next_char(self):
        if self.char_index < self._current_total_chars():
            self.char_index += 1; self.update()
        else:
            self.char_timer.stop()

    def update_shake(self):
        if not self.full_text or self.char_index == 0: return
        update_char_shakes(self.char_shakes, self.shake_intensity)
        self.update()

    def update_fading(self):
        if not self.fading_lines: return
        self.fading_lines = [f for f in self.fading_lines if f.update()]
        self.update()

    def stop_lyric(self):
        self.char_timer.stop(); self.shake_timer.stop(); self.line_timer.stop()
        self.full_text = ""; self.full_lines = []; self.char_index = 0
        self.lyric_timeline = []; self.current_line = 0
        self.fading_lines = []; self.char_shakes = []
        self.use_external_sync = False
        self.external_position_ms = None
        self.last_external_position_ms = None
        self.last_external_duration_ms = 0
        self.last_external_seen_at_ms = 0
        self.external_stall_count = 0
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self); painter.setRenderHint(QPainter.Antialiasing)
        for f in self.fading_lines: f.draw(painter)
        if self.char_index == 0 or not self.full_text: return
        visible_lines = visible_lines_for_index(self.full_lines, self.char_index)
        painter.save()
        if self.perspective_enabled:
            painter.setTransform(self.persp_transform, True)
        painter.translate(self.x, self.y)
        draw_lyric_lines(
            painter, visible_lines, self.char_shakes, self.font, self.angle,
            self.text_color, self.stroke_color, self.stroke_width, self.mode,
            self.spacing, self.glow, self.glow_color, self.glow_size,
            self.glow_alpha
        )
        painter.restore()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape: QApplication.quit()

# ==================== 控制面板 ====================
class ControlPanel(QWidget):
    def on_loop_changed(self, state):
        is_checked = state == Qt.Checked
        self.lyric_window.loop = is_checked
        if is_checked:
            self.auto_switch_check.blockSignals(True)
            self.auto_switch_check.setChecked(False)
            self.auto_switch_check.blockSignals(False)
            self.lyric_window.auto_switch_enabled = False

    def on_auto_switch_changed(self, state):
        is_checked = state == Qt.Checked
        self.lyric_window.auto_switch_enabled = is_checked
        if is_checked:
            self.loop_check.blockSignals(True)
            self.loop_check.setChecked(False)
            self.loop_check.blockSignals(False)
            self.lyric_window.loop = False
            if self.media_snapshot.get('available'):
                LyricFetcher.fetch_and_set(
                    self, song=self.media_snapshot.get('title'),
                    artist=self.media_snapshot.get('artist'),
                    position_ms=self.media_snapshot.get('position_ms'),
                    duration_ms=self.media_snapshot.get('duration_ms'),
                    song_id=self.media_snapshot.get('song_id'),
                    auto=True
                )

    def on_auto_switch(self):
        self.status.setText("状态：检测到切歌，自动获取...")
        QApplication.processEvents()
        LyricFetcher.fetch_and_set(self, auto=True)

    def lyric_mode(self):
        return self.lyric_mode_combo.currentData() if hasattr(self, 'lyric_mode_combo') else 'original'

    def setup_tray_icon(self):
        self.tray_icon = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return

        self.tray_icon = QSystemTrayIcon(app_icon(), self)
        self.tray_icon.setToolTip("歌词字幕器")

        tray_menu = QMenu(self)
        show_action = QAction("显示控制面板", self)
        hide_action = QAction("隐藏到托盘", self)
        stop_action = QAction("停止歌词", self)
        exit_action = QAction("退出程序", self)

        show_action.triggered.connect(self.restore_from_tray)
        hide_action.triggered.connect(self.hide_to_tray)
        stop_action.triggered.connect(self.stop)
        exit_action.triggered.connect(self.quit_from_tray)

        tray_menu.addAction(show_action)
        tray_menu.addAction(hide_action)
        tray_menu.addSeparator()
        tray_menu.addAction(stop_action)
        tray_menu.addSeparator()
        tray_menu.addAction(exit_action)

        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.activated.connect(self.on_tray_activated)
        self.tray_icon.show()

    def can_minimize_to_tray(self):
        return self.tray_icon is not None and self.tray_icon.isVisible()

    def on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.restore_from_tray()

    def restore_from_tray(self):
        self.show()
        self.setWindowState((self.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive)
        self.raise_()
        self.activateWindow()

    def hide_to_tray(self):
        if not self.can_minimize_to_tray():
            return False
        save_all_config(self, self.presets, self.players)
        self.hide()
        if not self.tray_notice_shown:
            self.tray_icon.showMessage(
                "歌词字幕器仍在运行",
                "可从系统托盘图标恢复控制面板或退出程序。",
                QSystemTrayIcon.Information,
                3000
            )
            self.tray_notice_shown = True
        return True

    def quit_from_tray(self):
        self.is_quitting = True
        self.close()

    def ask_close_action(self):
        msg = QMessageBox(self)
        msg.setIcon(QMessageBox.Question)
        msg.setWindowTitle("关闭程序")
        msg.setText("关闭控制面板时，你想直接退出还是最小化到系统托盘？")
        msg.setInformativeText("最小化到托盘后，歌词同步会继续运行；右键托盘图标可退出。")

        remember_check = QCheckBox("不再询问，记住我的选择")
        msg.setCheckBox(remember_check)

        tray_button = msg.addButton("最小化到托盘", QMessageBox.AcceptRole)
        exit_button = msg.addButton("直接关闭", QMessageBox.DestructiveRole)
        cancel_button = msg.addButton("取消", QMessageBox.RejectRole)
        msg.setDefaultButton(tray_button)
        msg.exec_()

        clicked = msg.clickedButton()
        if clicked == cancel_button:
            return None

        action = CLOSE_ACTION_TRAY if clicked == tray_button else CLOSE_ACTION_EXIT
        if action == CLOSE_ACTION_TRAY and not self.can_minimize_to_tray():
            QMessageBox.warning(self, "系统托盘不可用", "当前系统托盘不可用，程序将直接关闭。")
            return CLOSE_ACTION_EXIT

        if remember_check.isChecked():
            self.close_action = action
            save_all_config(self, self.presets, self.players)
        return action

    def shutdown_application(self):
        save_all_config(self, self.presets, self.players)
        self.sync_timer.stop()
        if self.media_worker:
            self.media_worker.stop()
            self.media_worker.wait(1500)
        for worker in list(self.fetch_workers):
            worker.wait(1500)
        if self.tray_icon:
            self.tray_icon.hide()
        self.lyric_window.close()

    def pause_lyrics_until_fetch(self, message=None):
        self.loaded_track_key = None
        self.loaded_track_fallback_key = None
        self.loaded_track_title = ''
        self.loaded_track_artist = ''
        self.loaded_song_id = None
        self.lyric_window.stop_lyric()
        if message:
            self.status.setText(message)

    def on_media_snapshot(self, snapshot):
        self.media_snapshot = snapshot or {}
        if not self.media_snapshot.get('available'):
            return
        title = self.media_snapshot.get('title', '')
        artist = self.media_snapshot.get('artist', '')
        song_id = self.media_snapshot.get('song_id')
        key = make_track_key(title, artist, song_id)
        fallback_key = make_title_artist_key(title, artist)
        if not key.strip('|'):
            return

        if self._snapshot_matches_track(
            self.media_snapshot,
            self.loaded_track_key,
            getattr(self, 'loaded_track_fallback_key', None),
            self.loaded_song_id,
            getattr(self, 'loaded_track_title', ''),
            getattr(self, 'loaded_track_artist', '')
        ):
            if self._song_id_text(song_id):
                self.loaded_song_id = self._song_id_text(song_id)
                self.loaded_track_key = key
            elif not self.loaded_track_key:
                self.loaded_track_key = key
            self.loaded_track_fallback_key = fallback_key
            self.current_track_key = key
            self.current_track_fallback_key = fallback_key
            self._apply_external_sync_position(
                self.media_snapshot.get('position_ms', 0),
                self.media_snapshot.get('playing', True),
                self.media_snapshot.get('duration_ms', 0),
                self.media_snapshot.get('position_source')
            )

        if key != self.current_track_key:
            self.current_track_key = key
            self.current_track_fallback_key = fallback_key
            should_sync = (
                self.source_combo.currentText() == "网易云" and
                (self.auto_switch_check.isChecked() or self.player_sync_enabled)
            )
            if should_sync:
                self.pause_lyrics_until_fetch(f"状态：检测到「{title}」，正在同步歌词...")
                LyricFetcher.fetch_and_set(
                    self, song=title, artist=artist,
                    position_ms=self.media_snapshot.get('position_ms'),
                    duration_ms=self.media_snapshot.get('duration_ms'),
                    song_id=song_id,
                    auto=True
                )

    def on_media_error(self, message):
        if not self.auto_switch_check.isChecked():
            return
        self.status.setText(f"状态：{message}")

    @staticmethod
    def _position_source_rank(source):
        ranks = {
            'cloudmusicElog': 6,
            'cloudmusicMemory': 5,
            'smtc': 4,
            'historyTracksById': 4,
            'historyTracks': 3,
            'sessionClock': 1,
            'none': 0,
            None: 0
        }
        return ranks.get(source, 1)

    @staticmethod
    def _song_id_text(song_id):
        return str(song_id).strip() if LyricSearchEngine._valid_song_id(song_id) else None

    @staticmethod
    def _same_title_artist_pair(left_title, left_artist, right_title, right_artist):
        left_title_n = LyricSearchEngine._normalize(left_title)
        right_title_n = LyricSearchEngine._normalize(right_title)
        if not left_title_n or not right_title_n:
            return False
        title_matches = (
            left_title_n == right_title_n or
            left_title_n in right_title_n or
            right_title_n in left_title_n
        )
        if not title_matches:
            return False

        left_artist_n = LyricSearchEngine._normalize(left_artist)
        right_artist_n = LyricSearchEngine._normalize(right_artist)
        if not left_artist_n or not right_artist_n:
            return True
        return (
            left_artist_n == right_artist_n or
            left_artist_n in right_artist_n or
            right_artist_n in left_artist_n
        )

    def _snapshot_matches_track(self, snapshot, key=None, fallback_key=None,
                                song_id=None, title='', artist=''):
        if not snapshot or not snapshot.get('available'):
            return False

        snapshot_song_id = snapshot.get('song_id')
        requested_song_id = self._song_id_text(song_id)
        snapshot_song_id_text = self._song_id_text(snapshot_song_id)
        if requested_song_id and snapshot_song_id_text:
            if requested_song_id != snapshot_song_id_text:
                return False
            return True

        snapshot_title = snapshot.get('title', '')
        snapshot_artist = snapshot.get('artist', '')
        snapshot_key = make_track_key(snapshot_title, snapshot_artist, snapshot_song_id)
        snapshot_fallback_key = make_title_artist_key(snapshot_title, snapshot_artist)
        candidate_keys = {value for value in (key, fallback_key) if value}
        if snapshot_key in candidate_keys or snapshot_fallback_key in candidate_keys:
            return True
        return self._same_title_artist_pair(title, artist, snapshot_title, snapshot_artist)

    def _latest_snapshot_for_key(self, key, fallback_key=None, song_id=None,
                                 title='', artist=''):
        snapshot = self.media_snapshot or {}
        if self._snapshot_matches_track(snapshot, key, fallback_key, song_id, title, artist):
            return snapshot
        return None

    def _auto_fetch_context_is_current(self, key, context, song_id=None):
        fallback_key = context.get('fallback_key')
        if not fallback_key:
            fallback_key = make_title_artist_key(
                context.get('title', ''),
                context.get('artist', '')
            )
        requested_song_id = self._song_id_text(song_id or context.get('song_id'))
        snapshot = self.media_snapshot or {}
        snapshot_song_id = self._song_id_text(snapshot.get('song_id'))
        if snapshot.get('available') and requested_song_id and snapshot_song_id:
            if requested_song_id != snapshot_song_id:
                return False
        if key and key == self.current_track_key:
            return True
        if fallback_key and fallback_key == getattr(self, 'current_track_fallback_key', None):
            return True
        return self._latest_snapshot_for_key(
            key,
            fallback_key,
            song_id or context.get('song_id'),
            context.get('title', ''),
            context.get('artist', '')
        ) is not None

    def _resolve_auto_start_position(self, key, context, result, duration_ms):
        position_ms = int(context.get('position_ms') or 0)
        duration_ms = int(duration_ms or context.get('duration_ms') or 0)
        source = context.get('position_source') or 'context'
        playing = (self.media_snapshot or {}).get('playing', True)

        snapshot = self._latest_snapshot_for_key(
            key,
            context.get('fallback_key'),
            result.get('song_id') or context.get('song_id'),
            context.get('title', ''),
            context.get('artist', '')
        )
        if snapshot:
            latest_source = snapshot.get('position_source')
            latest_position = int(snapshot.get('position_ms') or 0)
            if self._position_source_rank(latest_source) >= self._position_source_rank(source):
                position_ms = latest_position
                source = latest_source or source
            if snapshot.get('duration_ms'):
                duration_ms = int(snapshot.get('duration_ms') or duration_ms)
            playing = snapshot.get('playing', playing)

        song_id = result.get('song_id') or context.get('song_id')
        if song_id and self.source_combo.currentText() == "网易云" and self.media_worker:
            history_progress = self.media_worker._netease_history_progress_by_id(
                song_id, playing=playing)
            should_use_history = (
                history_progress and (
                    self._position_source_rank(history_progress.get('position_source')) > self._position_source_rank(source) or
                    source in ('context', 'sessionClock', 'historyTracks', 'none', None)
                )
            )
            if should_use_history:
                position_ms = int(history_progress.get('position_ms') or position_ms)
                source = history_progress.get('position_source') or source
                if history_progress.get('duration_ms'):
                    duration_ms = int(history_progress.get('duration_ms') or duration_ms)

        if duration_ms > 0:
            position_ms = min(max(0, position_ms), duration_ms)
        else:
            position_ms = max(0, position_ms)
        return position_ms, duration_ms, source

    def _resolve_live_sync_position(self):
        if self.source_combo.currentText() != "网易云":
            return None
        if not self.loaded_track_key or not self.lyric_window.use_external_sync:
            return None

        snapshot = self._latest_snapshot_for_key(
            self.loaded_track_key,
            getattr(self, 'loaded_track_fallback_key', None),
            self.loaded_song_id,
            getattr(self, 'loaded_track_title', ''),
            getattr(self, 'loaded_track_artist', '')
        )
        position_ms = 0
        duration_ms = self.lyric_window.song_duration or 0
        source = 'none'
        playing = True

        if snapshot:
            position_ms = int(snapshot.get('position_ms') or 0)
            duration_ms = int(snapshot.get('duration_ms') or duration_ms or 0)
            source = snapshot.get('position_source') or source
            playing = snapshot.get('playing', playing)

        if self.loaded_song_id and self.media_worker:
            history_progress = self.media_worker._netease_history_progress_by_id(
                self.loaded_song_id, playing=playing)
            should_use_history = (
                history_progress and (
                    self._position_source_rank(history_progress.get('position_source')) > self._position_source_rank(source) or
                    source in ('sessionClock', 'historyTracks', 'none', None)
                )
            )
            if should_use_history:
                position_ms = int(history_progress.get('position_ms') or position_ms)
                duration_ms = int(history_progress.get('duration_ms') or duration_ms or 0)
                source = history_progress.get('position_source') or source

        if source == 'none':
            return None
        if duration_ms > 0:
            position_ms = min(max(0, position_ms), duration_ms)
        else:
            position_ms = max(0, position_ms)
        return position_ms, playing, duration_ms, source

    def _apply_external_sync_position(self, position_ms, playing, duration_ms, source):
        try:
            position_ms = max(0, int(position_ms or 0))
        except (TypeError, ValueError):
            return
        local_position = self.lyric_window._position_from_start_time()
        reliable_seek_source = source in ('cloudmusicElog', 'smtc', 'cloudmusicMemory')
        force = reliable_seek_source and abs(position_ms - local_position) >= 900
        self.lyric_window.set_external_position(
            position_ms, playing, duration_ms, force=force
        )

    def sync_current_playback_position(self):
        resolved = self._resolve_live_sync_position()
        if not resolved:
            return
        position_ms, playing, duration_ms, source = resolved
        self._apply_external_sync_position(position_ms, playing, duration_ms, source)

    def begin_lyric_fetch(self, song, artist='', auto=False,
                          position_ms=None, duration_ms=None,
                          song_id=None, force=False):
        source = self.source_combo.currentText()
        lyric_mode = self.lyric_mode()
        key = make_track_key(song, artist, song_id)
        fallback_key = make_title_artist_key(song, artist)
        if auto and key.strip('|'):
            self.current_track_key = key
            self.current_track_fallback_key = fallback_key
        if not force and key in self.pending_track_keys:
            return
        already_loaded = (
            auto and not force and self._snapshot_matches_track(
                {
                    'available': True,
                    'title': song,
                    'artist': artist,
                    'song_id': song_id
                },
                self.loaded_track_key,
                getattr(self, 'loaded_track_fallback_key', None),
                self.loaded_song_id,
                getattr(self, 'loaded_track_title', ''),
                getattr(self, 'loaded_track_artist', '')
            )
        )
        if already_loaded:
            playing = (self.media_snapshot or {}).get('playing', True)
            self._apply_external_sync_position(
                position_ms or 0, playing, duration_ms or 0,
                (self.media_snapshot or {}).get('position_source')
            )
            return

        self.pending_track_keys.add(key)
        context = {
            'key': key,
            'auto': auto,
            'position_ms': position_ms or 0,
            'duration_ms': duration_ms or 0,
            'song_id': str(song_id).strip() if LyricSearchEngine._valid_song_id(song_id) else None,
            'fallback_key': fallback_key,
            'title': song,
            'artist': artist or '',
            'position_source': (self.media_snapshot or {}).get('position_source'),
            'started_at': time.time()
        }
        worker = LyricFetchWorker(
            song, artist, source, lyric_mode,
            song_id=song_id,
            duration_ms=duration_ms or 0,
            context=context,
            parent=self
        )
        worker.result_ready.connect(self.on_lyric_fetch_finished)
        worker.finished.connect(worker.deleteLater)
        self.fetch_workers.append(worker)
        lookup_label = "songId 获取" if source == "网易云" and context.get('song_id') else "搜索"
        self.status.setText(f"状态：从{source}{lookup_label}「{song}」...")
        worker.start()

    def schedule_fetch_retry(self, result):
        context = result.get('context', {})
        song_id = context.get('song_id') or result.get('song_id')
        key = context.get('key') or make_track_key(
            result.get('requested_song'), result.get('requested_artist'), song_id)
        if not context.get('auto') or not self._auto_fetch_context_is_current(key, context, song_id):
            return
        attempts = self.fetch_retry_counts.get(key, 0)
        if attempts >= 5:
            self.pause_lyrics_until_fetch(
                f"状态：未获取到歌词，已暂停显示并停止重试：{result.get('error')}"
            )
            return
        self.fetch_retry_counts[key] = attempts + 1
        delay_ms = min(30000, [2000, 5000, 10000, 20000, 30000][attempts])
        song = result.get('requested_song', '')
        artist = result.get('requested_artist', '')
        self.status.setText(f"状态：歌词获取失败，{delay_ms // 1000}s 后重试：{result.get('error')}")
        def retry_current_track():
            if not self._auto_fetch_context_is_current(key, context, song_id):
                return
            self.begin_lyric_fetch(
                song, artist, auto=True,
                position_ms=(self.media_snapshot or {}).get('position_ms', 0),
                duration_ms=(self.media_snapshot or {}).get('duration_ms', 0),
                song_id=song_id,
                force=True
            )
        QTimer.singleShot(delay_ms, retry_current_track)

    def on_lyric_fetch_finished(self, result):
        worker = self.sender()
        if worker in self.fetch_workers:
            self.fetch_workers.remove(worker)
        context = result.get('context', {})
        song_id = context.get('song_id') or result.get('song_id')
        key = context.get('key') or make_track_key(
            result.get('requested_song'), result.get('requested_artist'), song_id)
        self.pending_track_keys.discard(key)

        if context.get('auto') and not self._auto_fetch_context_is_current(key, context, song_id):
            return

        if not result.get('ok'):
            error = result.get('error') or "未获取到歌词"
            self.pause_lyrics_until_fetch(f"状态：未获取到歌词，已暂停显示：{error}")
            self.schedule_fetch_retry(result)
            return

        duration = result.get('duration') or context.get('duration_ms') or 0
        start_position_ms = context.get('position_ms') if context.get('auto') else None
        start_source = context.get('position_source') or 'manual'
        if context.get('auto'):
            start_position_ms, duration, start_source = self._resolve_auto_start_position(
                key, context, result, duration)
        self.fetch_retry_counts.pop(key, None)
        loaded_title = result.get('matched_title') or result.get('requested_song') or context.get('title', '')
        loaded_artist = result.get('matched_artist') or result.get('requested_artist') or context.get('artist', '')
        snapshot = self._latest_snapshot_for_key(
            key,
            context.get('fallback_key'),
            song_id,
            context.get('title', ''),
            context.get('artist', '')
        )
        if snapshot:
            loaded_title = snapshot.get('title') or loaded_title
            loaded_artist = snapshot.get('artist') or loaded_artist
            song_id = snapshot.get('song_id') or song_id
        self.loaded_song_id = self._song_id_text(song_id) or self._song_id_text(result.get('song_id'))
        self.loaded_track_key = make_track_key(loaded_title, loaded_artist, self.loaded_song_id)
        self.loaded_track_fallback_key = make_title_artist_key(loaded_title, loaded_artist)
        self.loaded_track_title = loaded_title
        self.loaded_track_artist = loaded_artist
        if context.get('auto') and self.loaded_track_key.strip('|'):
            self.current_track_key = self.loaded_track_key
            self.current_track_fallback_key = self.loaded_track_fallback_key
        self.text_input.setPlainText(result.get('text', ''))
        self.lyric_window.song_duration = duration
        matched = result.get('matched_title') or result.get('requested_song')
        source_labels = {
            'neteaseCache': '本地缓存',
            'neteaseSongIdApi': 'songId接口',
            'neteaseSearch': '搜索匹配'
        }
        source_label = source_labels.get(result.get('lyric_source'), result.get('lyric_source') or '')
        source_note = f"，歌词来源：{source_label}" if source_label else ""
        if context.get('auto'):
            self.status.setText(
                f"状态：已获取「{matched}」的歌词，同步到 {start_position_ms // 1000}s（{start_source}{source_note}）")
        else:
            self.status.setText(f"状态：已获取「{matched}」的歌词{source_note}")
        self.start(
            start_position_ms=start_position_ms,
            external_sync=bool(context.get('auto')),
            duration_ms=duration
        )

    def debug_info(self):
        w = self.lyric_window
        info = f"""
        === Debug Info ===
        auto_switch_enabled: {w.auto_switch_enabled}
        player_sync_enabled: {self.player_sync_enabled}
        auto_switch_delay:   {w.auto_switch_delay}
        _song_finished:      {w._song_finished}
        _song_end_time:      {w._song_end_time}
        _skip_seconds:       {w._skip_seconds}
        song_duration:       {w.song_duration}
        loop:                {w.loop}
        current_line:        {w.current_line}
        current_track_key:    {self.current_track_key}
        current_fallback_key: {self.current_track_fallback_key}
        loaded_track_key:     {self.loaded_track_key}
        loaded_fallback_key:  {self.loaded_track_fallback_key}
        loaded_song_id:       {self.loaded_song_id}
        timeline 长度:       {len(w.lyric_timeline)}
        start_time:          {w.start_time}
        elapsed:             {time.time() * 1000 - w.start_time if w.start_time > 0 else 0:.0f} ms
        ==================
        """
        print(info)
        self.status.setText("Debug 信息已输出到控制台")    

    def __init__(self):
        super().__init__()
        self.setWindowTitle("歌词字幕器 - 控制面板")
        self.setWindowIcon(app_icon())
        self.setWindowFlags(Qt.Window | Qt.WindowStaysOnTopHint)
        self.current_color = QColor("#fffeef"); self.current_stroke_color = QColor("#d8a523")
        self.current_glow_color = QColor("#d8a523")
        self.media_snapshot = {}
        self.current_track_key = None
        self.current_track_fallback_key = None
        self.loaded_track_key = None
        self.loaded_track_fallback_key = None
        self.loaded_track_title = ''
        self.loaded_track_artist = ''
        self.loaded_song_id = None
        self.player_sync_enabled = False
        self.waiting_initial_snapshot_fetch = False
        self.pending_track_keys = set()
        self.fetch_retry_counts = {}
        self.fetch_workers = []
        self.media_worker = None
        self.sync_timer = QTimer(self)
        self.sync_timer.timeout.connect(self.sync_current_playback_position)
        all_data = load_all_config()
        self.presets = all_data['presets']; self.players = all_data.get('players', dict(DEFAULT_PLAYERS))
        settings = all_data['settings']
        self.close_action = settings.get('close_action', CLOSE_ACTION_ASK)
        if self.close_action not in VALID_CLOSE_ACTIONS:
            self.close_action = CLOSE_ACTION_ASK
        self.is_quitting = False
        self.tray_notice_shown = False
        self.tray_icon = None
        self.lyric_window = LyricWindow(); self.lyric_window.show()
        self.lyric_window.auto_switch_callback = self.on_auto_switch
        outer_layout = QVBoxLayout(self); outer_layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        layout = QVBoxLayout(content); layout.setSpacing(6)
        


        # 缩放
        zoom_layout = QHBoxLayout()
        zoom_layout.addWidget(QLabel("界面缩放："))
        self.zoom_slider = QSlider(Qt.Horizontal); self.zoom_slider.setRange(70, 150)
        self.zoom_slider.setValue(100); self.zoom_label = QLabel("100%")
        self.zoom_slider.valueChanged.connect(lambda v: self.zoom_label.setText(f"{v}%"))
        self.zoom_slider.sliderReleased.connect(self.apply_zoom)
        zoom_layout.addWidget(self.zoom_slider); zoom_layout.addWidget(self.zoom_label)
        layout.addLayout(zoom_layout)

        # 播放器选择
        player_layout = QHBoxLayout()
        player_layout.addWidget(QLabel("播放器："))
        self.player_combo = QComboBox(); self.refresh_player_list()
        player_layout.addWidget(self.player_combo)
        btn_add_p = QPushButton("+"); btn_add_p.setMaximumWidth(30)
        btn_add_p.clicked.connect(self.add_custom_player); player_layout.addWidget(btn_add_p)
        btn_del_p = QPushButton("-"); btn_del_p.setMaximumWidth(30)
        btn_del_p.clicked.connect(self.delete_player); player_layout.addWidget(btn_del_p)
        player_layout.addStretch()
        layout.addLayout(player_layout)

        # 歌词源选择
        source_layout = QHBoxLayout()
        source_layout.addWidget(QLabel("歌词源："))
        self.source_combo = QComboBox()
        self.source_combo.addItems(["网易云", "QQ音乐", "酷狗"])
        source_layout.addWidget(self.source_combo)
        source_layout.addStretch()
        layout.addLayout(source_layout)

        layout.addWidget(QLabel("歌词（粘贴LRC格式）："))
        self.text_input = QTextEdit(); self.text_input.setMinimumHeight(120)
        layout.addWidget(self.text_input)

        fetch_btn = QPushButton("🎵 从播放器获取当前歌词")
        fetch_btn.clicked.connect(self.fetch_lyric); layout.addWidget(fetch_btn)
        # 3D透视开关
        self.perspective_check = QCheckBox("3D透视(测试)")
        self.perspective_check.setChecked(True)
        self.perspective_check.stateChanged.connect(
            lambda state: setattr(self.lyric_window, 'perspective_enabled', state == Qt.Checked))
        layout.addWidget(self.perspective_check)

        # 透视X
        px_layout = QHBoxLayout()
        px_layout.addWidget(QLabel("透视X："))
        self.persp_x_slider = QSlider(Qt.Horizontal)
        self.persp_x_slider.setRange(0, 100)
        self.persp_x_slider.setValue(5)
        self.persp_x_label = QLabel("0.00005")
        self.persp_x_slider.valueChanged.connect(
            lambda v: (setattr(self.lyric_window, 'persp_x_strength', v/1000000),
                       self.persp_x_label.setText(f"{v/1000000:.6f}")))
        px_layout.addWidget(self.persp_x_slider)
        px_layout.addWidget(self.persp_x_label)
        layout.addLayout(px_layout)

        # 透视Y
        py_layout = QHBoxLayout()
        py_layout.addWidget(QLabel("透视Y："))
        self.persp_y_slider = QSlider(Qt.Horizontal)
        self.persp_y_slider.setRange(0, 100)
        self.persp_y_slider.setValue(30)
        self.persp_y_label = QLabel("0.00030")
        self.persp_y_slider.valueChanged.connect(
            lambda v: (setattr(self.lyric_window, 'persp_y_strength', v/100000),
                       self.persp_y_label.setText(f"{v/100000:.5f}")))
        py_layout.addWidget(self.persp_y_slider)
        py_layout.addWidget(self.persp_y_label)
        layout.addLayout(py_layout)

        # 水平补偿 
        comp_layout = QHBoxLayout()
        comp_layout.addWidget(QLabel("水平补偿："))
        self.persp_comp_slider = QSlider(Qt.Horizontal)
        self.persp_comp_slider.setRange(0, 100)
        self.persp_comp_slider.setValue(3)
        self.persp_comp_label = QLabel("0.03")
        self.persp_comp_slider.valueChanged.connect(
            lambda v: (setattr(self.lyric_window, 'persp_compensation', v/100),
                       self.persp_comp_label.setText(f"{v/100:.2f}")))
        comp_layout.addWidget(self.persp_comp_slider)
        comp_layout.addWidget(self.persp_comp_label)
        layout.addLayout(comp_layout)
        # 选项行
        options_row = QHBoxLayout()
        options_row.addWidget(QLabel("歌词："))
        self.lyric_mode_combo = QComboBox()
        self.lyric_mode_combo.addItem("原文", "original")
        self.lyric_mode_combo.addItem("翻译", "translation")
        self.lyric_mode_combo.addItem("双语", "bilingual")
        self.lyric_mode_combo.addItem("有翻译则翻译", "smart")
        options_row.addWidget(self.lyric_mode_combo)
        self.loop_check = QCheckBox("单曲循环"); self.loop_check.setChecked(True)
        self.loop_check.stateChanged.connect(self.on_loop_changed)
        options_row.addWidget(self.loop_check)
        self.auto_switch_check = QCheckBox("自动切换歌曲"); self.auto_switch_check.setChecked(False)
        self.auto_switch_check.stateChanged.connect(self.on_auto_switch_changed)
        options_row.addWidget(self.auto_switch_check)
        options_row.addStretch()
        layout.addLayout(options_row)

        # 启动延时
        delay_layout = QHBoxLayout()
        delay_layout.addWidget(QLabel("启动延时："))
        self.delay_combo = QComboBox()
        self.delay_combo.addItems(["0s", "1s", "2s", "3s", "5s"])
        delay_layout.addWidget(self.delay_combo)
        delay_layout.addStretch()
        layout.addLayout(delay_layout)

        # 预设 + 模式
        top_row = QHBoxLayout()
        top_row.addWidget(QLabel("预设："))
        self.preset_combo = QComboBox(); self.preset_combo.setMinimumWidth(80)
        self.refresh_preset_list(); self.preset_combo.currentTextChanged.connect(self.load_preset)
        top_row.addWidget(self.preset_combo)
        btn_new = QPushButton("+"); btn_new.setMaximumWidth(30); btn_new.clicked.connect(self.new_preset)
        top_row.addWidget(btn_new)
        btn_del = QPushButton("-"); btn_del.setMaximumWidth(30); btn_del.clicked.connect(self.delete_preset)
        top_row.addWidget(btn_del); top_row.addStretch()
        top_row.addWidget(QLabel("模式："))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("中文", "chinese"); self.mode_combo.addItem("英文", "english")
        self.mode_combo.setMaximumWidth(80); top_row.addWidget(self.mode_combo)
        layout.addLayout(top_row)

        # 发光
        glow_layout = QHBoxLayout()
        self.glow_check = QCheckBox("发光"); self.glow_check.setChecked(True)
        glow_layout.addWidget(self.glow_check)
        glow_layout.addWidget(QLabel("光色："))
        self.glow_color_btn = QPushButton(); self.glow_color_btn.setFixedSize(30, 30)
        self.glow_color_btn.setStyleSheet(f"background-color:{self.current_glow_color.name()};")
        self.glow_color_btn.clicked.connect(self.pick_glow_color)
        glow_layout.addWidget(self.glow_color_btn); glow_layout.addStretch()
        layout.addLayout(glow_layout)

        gsl = QHBoxLayout(); gsl.addWidget(QLabel("光晕粗细："))
        self.glow_size_slider = QSlider(Qt.Horizontal); self.glow_size_slider.setRange(4, 30)
        self.glow_size_slider.setValue(4); self.glow_size_label = QLabel("4")
        self.glow_size_slider.valueChanged.connect(lambda v: self.glow_size_label.setText(str(v)))
        gsl.addWidget(self.glow_size_slider); gsl.addWidget(self.glow_size_label)
        layout.addLayout(gsl)

        gal = QHBoxLayout(); gal.addWidget(QLabel("光晕透明度："))
        self.glow_alpha_slider = QSlider(Qt.Horizontal); self.glow_alpha_slider.setRange(10, 120)
        self.glow_alpha_slider.setValue(82); self.glow_alpha_label = QLabel("82")
        self.glow_alpha_slider.valueChanged.connect(lambda v: self.glow_alpha_label.setText(str(v)))
        gal.addWidget(self.glow_alpha_slider); gal.addWidget(self.glow_alpha_label)
        layout.addLayout(gal)

        fl = QHBoxLayout(); fl.addWidget(QLabel("字体："))
        self.font_combo = QFontComboBox(); self.font_combo.setCurrentFont(QFont("Microsoft YaHei"))
        fl.addWidget(self.font_combo); fl.addWidget(QLabel("大小："))
        self.font_size = QSpinBox(); self.font_size.setRange(10, 100); self.font_size.setValue(28)
        fl.addWidget(self.font_size); layout.addLayout(fl)
                # 推荐字体按钮
        fl_auto = QHBoxLayout()
        btn_auto_font = QPushButton("推荐字体")
        btn_auto_font.clicked.connect(self.auto_select_font)
        fl_auto.addWidget(btn_auto_font)
        fl_auto.addStretch()
        layout.addLayout(fl_auto)

        cl = QHBoxLayout(); cl.addWidget(QLabel("文字："))
        self.color_btn = QPushButton(); self.color_btn.setFixedSize(30, 30)
        self.color_btn.setStyleSheet(f"background-color:{self.current_color.name()};")
        self.color_btn.clicked.connect(self.pick_color); cl.addWidget(self.color_btn)
        cl.addWidget(QLabel("阴影："))
        self.stroke_btn = QPushButton(); self.stroke_btn.setFixedSize(30, 30)
        self.stroke_btn.setStyleSheet(f"background-color:{self.current_stroke_color.name()};")
        self.stroke_btn.clicked.connect(self.pick_stroke); cl.addWidget(self.stroke_btn)
        cl.addStretch(); layout.addLayout(cl)

        swl = QHBoxLayout(); swl.addWidget(QLabel("描边粗细："))
        self.stroke_spin = QDoubleSpinBox(); self.stroke_spin.setRange(0.0, 10.0)
        self.stroke_spin.setSingleStep(0.1); self.stroke_spin.setDecimals(1); self.stroke_spin.setValue(0.5)
        swl.addWidget(self.stroke_spin); swl.addWidget(QLabel("px")); layout.addLayout(swl)

        ssl = QHBoxLayout(); ssl.addWidget(QLabel("字间距："))
        self.spacing_spin = QDoubleSpinBox(); self.spacing_spin.setRange(-10.0, 30.0)
        self.spacing_spin.setSingleStep(0.5); self.spacing_spin.setDecimals(1); self.spacing_spin.setValue(5.0)
        ssl.addWidget(self.spacing_spin); ssl.addWidget(QLabel("px")); layout.addLayout(ssl)

        shl = QHBoxLayout(); shl.addWidget(QLabel("颤强："))
        self.shake_intensity_slider = QSlider(Qt.Horizontal); self.shake_intensity_slider.setRange(0, 10)
        self.shake_intensity_slider.setValue(2); self.shake_intensity_label = QLabel("2")
        self.shake_intensity_slider.valueChanged.connect(lambda v: self.shake_intensity_label.setText(str(v)))
        shl.addWidget(self.shake_intensity_slider); shl.addWidget(self.shake_intensity_label)
        layout.addLayout(shl)

        shvl = QHBoxLayout(); shvl.addWidget(QLabel("颤速："))
        self.shake_speed_slider = QSlider(Qt.Horizontal); self.shake_speed_slider.setRange(10, 200)
        self.shake_speed_slider.setValue(143); self.shake_speed_label = QLabel("143 ms")
        self.shake_speed_slider.valueChanged.connect(lambda v: self.shake_speed_label.setText(f"{v} ms"))
        shvl.addWidget(self.shake_speed_slider); shvl.addWidget(self.shake_speed_label)
        layout.addLayout(shvl)

        fsl = QHBoxLayout(); fsl.addWidget(QLabel("淡出速度："))
        self.fade_speed_slider = QSlider(Qt.Horizontal); self.fade_speed_slider.setRange(1, 15)
        self.fade_speed_slider.setValue(12); self.fade_speed_label = QLabel("12")
        self.fade_speed_slider.valueChanged.connect(lambda v: self.fade_speed_label.setText(str(v)))
        fsl.addWidget(self.fade_speed_slider); fsl.addWidget(self.fade_speed_label)
        layout.addLayout(fsl)

        rsl = QHBoxLayout(); rsl.addWidget(QLabel("上升速度："))
        self.rise_speed_slider = QSlider(Qt.Horizontal); self.rise_speed_slider.setRange(0, 5)
        self.rise_speed_slider.setValue(1); self.rise_speed_label = QLabel("1")
        self.rise_speed_slider.valueChanged.connect(lambda v: self.rise_speed_label.setText(str(v)))
        rsl.addWidget(self.rise_speed_slider); rsl.addWidget(self.rise_speed_label)
        layout.addLayout(rsl)

        ml = QHBoxLayout(); ml.addWidget(QLabel("留白："))
        self.margin_spin = QSpinBox(); self.margin_spin.setRange(0, 5000)
        self.margin_spin.setValue(4000); self.margin_spin.setSingleStep(100)
        ml.addWidget(self.margin_spin); ml.addWidget(QLabel("ms")); ml.addStretch()
        layout.addLayout(ml)

        mil = QHBoxLayout(); mil.addWidget(QLabel("长间隔阈值："))
        self.max_interval_spin = QSpinBox(); self.max_interval_spin.setRange(1000, 30000)
        self.max_interval_spin.setValue(16000); self.max_interval_spin.setSingleStep(1000)
        mil.addWidget(self.max_interval_spin); mil.addWidget(QLabel("ms")); mil.addStretch()
        layout.addLayout(mil)

        mdl = QHBoxLayout(); mdl.addWidget(QLabel("长间隔时长："))
        self.max_duration_spin = QSpinBox(); self.max_duration_spin.setRange(500, 10000)
        self.max_duration_spin.setValue(5000); self.max_duration_spin.setSingleStep(500)
        mdl.addWidget(self.max_duration_spin); mdl.addWidget(QLabel("ms")); mdl.addStretch()
        layout.addLayout(mdl)

        # 起始位置范围v1.3
        pos_layout = QHBoxLayout()
        pos_layout.addWidget(QLabel("X范围："))
        self.pos_x_min_s = QSlider(Qt.Horizontal)
        self.pos_x_min_s.setRange(0, 50); self.pos_x_min_s.setValue(5)
        self.pos_x_lbl = QLabel("5%")
        self.pos_x_min_s.valueChanged.connect(lambda v: (setattr(self.lyric_window, 'pos_x_min', v), self.pos_x_lbl.setText(f"{v}%")))
        pos_layout.addWidget(self.pos_x_min_s); pos_layout.addWidget(self.pos_x_lbl)
        pos_layout.addWidget(QLabel("~"))
        self.pos_x_max_s = QSlider(Qt.Horizontal)
        self.pos_x_max_s.setRange(50, 100); self.pos_x_max_s.setValue(85)
        self.pos_x_max_lbl = QLabel("85%")
        self.pos_x_max_s.valueChanged.connect(lambda v: (setattr(self.lyric_window, 'pos_x_max', v), self.pos_x_max_lbl.setText(f"{v}%")))
        pos_layout.addWidget(self.pos_x_max_s); pos_layout.addWidget(self.pos_x_max_lbl)
        layout.addLayout(pos_layout)

        pos_y_layout = QHBoxLayout()
        pos_y_layout.addWidget(QLabel("Y范围："))
        self.pos_y_min_s = QSlider(Qt.Horizontal)
        self.pos_y_min_s.setRange(0, 50); self.pos_y_min_s.setValue(5)
        self.pos_y_lbl = QLabel("5%")
        self.pos_y_min_s.valueChanged.connect(lambda v: (setattr(self.lyric_window, 'pos_y_min', v), self.pos_y_lbl.setText(f"{v}%")))
        pos_y_layout.addWidget(self.pos_y_min_s); pos_y_layout.addWidget(self.pos_y_lbl)
        pos_y_layout.addWidget(QLabel("~"))
        self.pos_y_max_s = QSlider(Qt.Horizontal)
        self.pos_y_max_s.setRange(50, 100); self.pos_y_max_s.setValue(75)
        self.pos_y_max_lbl = QLabel("75%")
        self.pos_y_max_s.valueChanged.connect(lambda v: (setattr(self.lyric_window, 'pos_y_max', v), self.pos_y_max_lbl.setText(f"{v}%")))
        pos_y_layout.addWidget(self.pos_y_max_s); pos_y_layout.addWidget(self.pos_y_max_lbl)
        layout.addLayout(pos_y_layout)

        al = QHBoxLayout(); al.addWidget(QLabel("角度："))
        self.angle_min = QSpinBox(); self.angle_min.setRange(-90, 90); self.angle_min.setValue(-10)
        al.addWidget(self.angle_min); al.addWidget(QLabel("~"))
        self.angle_max = QSpinBox(); self.angle_max.setRange(-90, 90); self.angle_max.setValue(10)
        al.addWidget(self.angle_max); al.addStretch(); layout.addLayout(al)

        bl = QHBoxLayout()
        self.start_btn = QPushButton("开始"); self.start_btn.clicked.connect(self.start)
        self.start_btn.setStyleSheet("background:#4CAF50;color:white;padding:10px;font-size:14px;")
        bl.addWidget(self.start_btn)
        self.stop_btn = QPushButton("停止"); self.stop_btn.clicked.connect(self.stop)
        self.stop_btn.setStyleSheet("background:#f44336;color:white;padding:10px;font-size:14px;")
        bl.addWidget(self.stop_btn); 
        self.debug_btn = QPushButton("Debug"); self.debug_btn.clicked.connect(self.debug_info)
        bl.addWidget(self.debug_btn)
        layout.addLayout(bl)

        self.status = QLabel("状态：就绪"); self.status.setAlignment(Qt.AlignCenter)
        self.status.setMaximumWidth(450)
        layout.addWidget(self.status)
        license_label = QLabel(
            "MIT License\n"
            "图标来源：Pixiv 用户 오릑；未取得使用授权，如有侵权请联系维护者更换。"
        )
        license_label.setWordWrap(True)
        license_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(license_label)

        scroll.setWidget(content); outer_layout.addWidget(scroll)
        self.setup_tray_icon()

        screen = QApplication.primaryScreen().geometry()
        screen_h = screen.height()
        self.setFixedSize(500, 700) if screen_h <= 1080 else self.setFixedSize(520, 900)

        

        # 加载设置
        if settings:
            try:
                self.current_color = QColor(settings.get('text_color', '#fffeef'))
                self.current_stroke_color = QColor(settings.get('stroke_color', '#d8a523'))
                self.current_glow_color = QColor(settings.get('glow_color', '#d8a523'))
                self.glow_check.setChecked(settings.get('glow_enabled', True))
                self.glow_size_slider.setValue(settings.get('glow_size', 4))
                self.glow_alpha_slider.setValue(settings.get('glow_alpha', 82))
                self.loop_check.setChecked(settings.get('loop', True))
                self.perspective_check.setChecked(settings.get('perspective_enabled', True))
                self.persp_x_slider.setValue(settings.get('persp_x_strength', 5))
                self.persp_y_slider.setValue(settings.get('persp_y_strength', 30))
                self.persp_comp_slider.setValue(settings.get('persp_compensation', 3))
                lyric_mode = settings.get('lyric_mode')
                if not lyric_mode:
                    lyric_mode = 'translation' if settings.get('trans_only', False) else 'original'
                idx = self.lyric_mode_combo.findData(lyric_mode)
                if idx >= 0: self.lyric_mode_combo.setCurrentIndex(idx)
                idx = self.mode_combo.findData(settings.get('mode', 'chinese'))
                if idx >= 0: self.mode_combo.setCurrentIndex(idx)
                self.font_combo.setCurrentFont(QFont(settings.get('font_family', 'Microsoft YaHei')))
                self.font_size.setValue(settings.get('font_size', 28))
                self.stroke_spin.setValue(settings.get('stroke_width', 0.5))
                self.spacing_spin.setValue(settings.get('spacing', 5.0))
                self.shake_intensity_slider.setValue(settings.get('shake_intensity', 2))
                self.shake_speed_slider.setValue(settings.get('shake_speed', 143))
                self.fade_speed_slider.setValue(settings.get('fade_speed', 12))
                self.rise_speed_slider.setValue(settings.get('rise_speed', 1))
                self.margin_spin.setValue(settings.get('margin_time', 4000))
                self.max_interval_spin.setValue(settings.get('max_interval', 16000))
                self.max_duration_spin.setValue(settings.get('max_duration', 5000))
                self.angle_min.setValue(settings.get('angle_min', -10))
                self.angle_max.setValue(settings.get('angle_max', 10))
                self.pos_x_min_s.setValue(settings.get('pos_x_min', 5))
                self.pos_x_max_s.setValue(settings.get('pos_x_max', 85))
                self.pos_y_min_s.setValue(settings.get('pos_y_min', 5))
                self.pos_y_max_s.setValue(settings.get('pos_y_max', 75))
                player_name = settings.get('player', '网易云音乐')
                idx = self.player_combo.findText(player_name)
                if idx >= 0: self.player_combo.setCurrentIndex(idx)
                source_name = settings.get('source', '网易云')
                idx = self.source_combo.findText(source_name)
                if idx >= 0: self.source_combo.setCurrentIndex(idx)
                delay_idx = settings.get('delay', 0)
                self.delay_combo.setCurrentIndex(delay_idx)
                self.color_btn.setStyleSheet(f"background-color:{self.current_color.name()};")
                self.stroke_btn.setStyleSheet(f"background-color:{self.current_stroke_color.name()};")
                self.glow_color_btn.setStyleSheet(f"background-color:{self.current_glow_color.name()};")
                self.auto_switch_check.setChecked(settings.get('auto_switch', False))
            except: pass

        self.media_worker = NeteaseMediaSessionWorker(interval_ms=250)
        self.media_worker.snapshot_ready.connect(self.on_media_snapshot)
        self.media_worker.error.connect(self.on_media_error)
        self.media_worker.start()
        self.sync_timer.start(250)
        

    def refresh_player_list(self):
        self.player_combo.blockSignals(True); self.player_combo.clear()
        self.player_combo.addItems(list(self.players.keys()))
        self.player_combo.blockSignals(False)

    def add_custom_player(self):
        name, ok = QInputDialog.getText(self, "自定义播放器", "输入播放器名称(成功添加播放器后，将以该名称显示在列表内)：")
        if ok and name.strip():
            name = name.strip()
            if name in self.players: QMessageBox.warning(self, "重复", "该播放器已存在！"); return
            proc, ok2 = QInputDialog.getText(self, "进程名", "输入进程名(打开任务管理器查看，快捷键：Shift+Ctrl+Esc)：")
            if ok2 and proc.strip():
                # 选择标题格式
                format_choice, ok3 = QInputDialog.getItem(
                    self, "窗口标题格式", "选择窗口标题格式(将鼠标保持在任务栏内的播放器程序上端，观察窗口名\n如显示“SAIKAI - Mili”，则选第一个)：",
                    ["歌名 - 歌手", "歌手 - 歌名", "自定义正则"], 0, False)
                if ok3:
                    if format_choice == "自定义正则":
                        pattern, ok4 = QInputDialog.getText(
                            self, "标题正则", "输入标题匹配正则：", text=r'^(.+?)\s*-\s*(.+)$')
                        if not ok4 or not pattern.strip():
                            return
                        pattern = pattern.strip()
                        swap = False
                    elif format_choice == "歌手 - 歌名":
                        pattern = r'^(.+?)\s*-\s*(.+)$'
                        swap = True
                    else:
                        pattern = r'^(.+?)\s*-\s*(.+)$'
                        swap = False
                    self.players[name] = {
                        "process": proc.strip(),
                        "pattern": pattern,
                        "swap": swap
                    }
                    self.refresh_player_list()
                    self.player_combo.setCurrentText(name)

    def delete_player(self):
        name = self.player_combo.currentText()
        if not name: return
        if len(self.players) <= 1: QMessageBox.warning(self, "不能删除", "至少保留一个播放器！"); return
        if QMessageBox.question(self, "删除播放器", f"确定删除「{name}」吗？") == QMessageBox.Yes:
            del self.players[name]; self.refresh_player_list()
            self.status.setText(f"状态：已删除播放器 {name}")

    def apply_zoom(self):
        scale = self.zoom_slider.value() / 100.0
        screen = QApplication.primaryScreen().geometry()
        base_h = 700 if screen.height() <= 1080 else 900
        self.setFixedSize(int(500 * scale), int(base_h * scale))

    def fetch_lyric(self):
        sync_current_player = self.source_combo.currentText() == "网易云"
        if sync_current_player:
            self.player_sync_enabled = True
            self.loop_check.blockSignals(True)
            self.loop_check.setChecked(False)
            self.loop_check.blockSignals(False)
            self.lyric_window.loop = False
            if (
                not (self.media_snapshot or {}).get('available') and
                not self.waiting_initial_snapshot_fetch
            ):
                self.waiting_initial_snapshot_fetch = True
                self.status.setText("状态：正在等待网易云播放状态...")

                def fetch_after_snapshot_tick():
                    if self.is_quitting:
                        return
                    self.waiting_initial_snapshot_fetch = False
                    LyricFetcher.fetch_and_set(self, auto=True, force=True)

                QTimer.singleShot(650, fetch_after_snapshot_tick)
                return
        LyricFetcher.fetch_and_set(
            self, auto=sync_current_player, force=sync_current_player
        )

    def refresh_preset_list(self):
        self.preset_combo.blockSignals(True); self.preset_combo.clear()
        self.preset_combo.addItems(list(self.presets.keys()))
        self.preset_combo.blockSignals(False)

    def new_preset(self):
        name, ok = QInputDialog.getText(self, "新建预设", "输入预设名称：")
        if ok and name.strip():
            name = name.strip()
            if name in self.presets: QMessageBox.warning(self, "重复", "该预设名称已存在！"); return
            self.presets[name] = {'text': self.current_color.name(), 'stroke': self.current_stroke_color.name(), 'glow': self.current_glow_color.name()}
            self.refresh_preset_list(); self.preset_combo.setCurrentText(name)
            self.status.setText(f"状态：已创建预设 {name}")

    def delete_preset(self):
        name = self.preset_combo.currentText()
        if not name: return
        if len(self.presets) <= 1: QMessageBox.warning(self, "不能删除", "至少保留一个预设！"); return
        if QMessageBox.question(self, "删除预设", f"确定删除「{name}」吗？") == QMessageBox.Yes:
            del self.presets[name]; self.refresh_preset_list()
            self.status.setText(f"状态：已删除预设 {name}")

    def pick_glow_color(self):
        c = QColorDialog.getColor(self.current_glow_color, self, "发光颜色")
        if c.isValid(): self.current_glow_color = c; self.glow_color_btn.setStyleSheet(f"background-color:{c.name()};")

    def load_preset(self, name):
        if name in self.presets:
            c = self.presets[name]
            self.current_color = QColor(c['text']); self.current_stroke_color = QColor(c['stroke'])
            self.current_glow_color = QColor(c.get('glow', '#ffffff'))
            self.color_btn.setStyleSheet(f"background-color:{self.current_color.name()};")
            self.stroke_btn.setStyleSheet(f"background-color:{self.current_stroke_color.name()};")
            self.glow_color_btn.setStyleSheet(f"background-color:{self.current_glow_color.name()};")
            self.status.setText(f"状态：已加载 {name}")
    def auto_select_font(self):
        from PyQt5.QtGui import QFontDatabase
        recommended = ["Mikodacs", "思源黑体 Bold"]
        available = [f for f in recommended if f in QFontDatabase().families()]
        if not available:
            self.status.setText("状态：未找到推荐字体")
            return
        current = self.font_combo.currentFont().family()
        # 找当前字体在列表里的位置，选下一个
        try:
            idx = available.index(current)
            next_idx = (idx + 1) % len(available)
        except ValueError:
            next_idx = 0
        chosen = available[next_idx]
        self.font_combo.setCurrentFont(QFont(chosen))
        self.status.setText(f"状态：已切换字体 {chosen}")
    def pick_color(self):
        c = QColorDialog.getColor(self.current_color, self, "文字颜色")
        if c.isValid(): self.current_color = c; self.color_btn.setStyleSheet(f"background-color:{c.name()};")

    def pick_stroke(self):
        c = QColorDialog.getColor(self.current_stroke_color, self, "阴影/描边颜色")
        if c.isValid(): self.current_stroke_color = c; self.stroke_btn.setStyleSheet(f"background-color:{c.name()};")

    def start(self, start_position_ms=None, external_sync=False, duration_ms=0):
        text = self.text_input.toPlainText().strip()
        if not text: self.status.setText("状态：请先输入歌词！"); return
        font = QFont(self.font_combo.currentFont().family(), self.font_size.value(), QFont.Bold)
        mode = self.mode_combo.currentData()
        self.lyric_window.loop = self.loop_check.isChecked()
        if duration_ms:
            self.lyric_window.song_duration = duration_ms
        delay = 0 if external_sync else int(self.delay_combo.currentText().replace('s', ''))
        self.lyric_window.start_lyric(
            text, font, self.current_color, self.current_stroke_color,
            self.stroke_spin.value(), self.angle_min.value(), self.angle_max.value(),
            self.margin_spin.value(), self.max_interval_spin.value(), self.max_duration_spin.value(),
            mode, self.spacing_spin.value(), self.shake_intensity_slider.value(),
            self.shake_speed_slider.value(), self.fade_speed_slider.value(),
            self.rise_speed_slider.value(), self.glow_check.isChecked(),
            self.current_glow_color, self.glow_size_slider.value(),
            self.glow_alpha_slider.value(), start_delay=delay,
            start_position_ms=start_position_ms, external_sync=external_sync
        )
        self.status.setText(f"状态：正在播放... 模式：{mode}")

    def stop(self):
        self.player_sync_enabled = False
        self.loaded_track_key = None
        self.loaded_track_fallback_key = None
        self.loaded_track_title = ''
        self.loaded_track_artist = ''
        self.loaded_song_id = None
        self.lyric_window.stop_lyric(); self.status.setText("状态：已停止")

    def closeEvent(self, event):
        action = self.close_action if self.close_action in VALID_CLOSE_ACTIONS else CLOSE_ACTION_ASK
        if not self.is_quitting:
            if action == CLOSE_ACTION_ASK:
                action = self.ask_close_action()
                if action is None:
                    event.ignore()
                    return
            if action == CLOSE_ACTION_TRAY:
                if self.hide_to_tray():
                    event.ignore()
                    return
                QMessageBox.warning(self, "系统托盘不可用", "当前系统托盘不可用，程序将直接关闭。")

        self.is_quitting = True
        self.shutdown_application()
        event.accept()
        app = QApplication.instance()
        if app:
            QTimer.singleShot(0, app.quit)

if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(app_icon())
    panel = ControlPanel()
    screen = app.primaryScreen().geometry()
    x = (screen.width() - panel.width()) // 2
    y = max(0, (screen.height() - panel.height()) // 2)
    panel.move(x, y); panel.show()
    panel.raise_(); panel.activateWindow()
    app.exec_()
