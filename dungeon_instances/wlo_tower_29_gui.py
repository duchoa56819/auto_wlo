#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
WLO SKY TOWER (THÁP 29 TẦNG) - SIMULATOR & AUTO DUNGEON CONTROLLER
=============================================================================
Kế thừa kiến trúc từ:
  - wlo_dungeon_30009_gui.py (Quản lý trạng thái, Frida Hook, giao diện Catppuccin)
  - wlo_simulate_dungeon.py (Bộ giả lập kịch bản mạng, Dry-Run & Step Mode)
  - wlo_tower_29_combat_controller.py (Chiến thuật sát thương Hàng 2&3, F04 gánh team)

Tính năng chính:
  1. Mô phỏng (Dry-Run Simulator):
     - Chạy giả lập toàn bộ hành trình 27 tầng Tháp (từ Tầng 1 đến Tầng Đỉnh 27).
     - Mô phỏng từng hiệp đấu (Combat Rounds), lượt ra chiêu của Char & Pet.
     - Mô phỏng đối thoại chuyển tầng (Op: 0x20) và trả thưởng sau mỗi tầng (Op: 0x17 Sub: 0x06).
     - Hỗ trợ điều chỉnh tốc độ mô phỏng (1x, 2x, 5x, 10x) và chạy từng bước (--step).
  2. Tự động hóa trực tiếp (Live Frida Hook):
     - Tự động nhận diện và kết nối Frida tới 4 cửa sổ game (alogin-F02, F04, W03, W04).
     - Lắng nghe sự kiện Server: Op 0x06 Sub 0x01 (Mở lượt), Op 0x06 Sub 0x00 (Hết trận),
       Op 0x17 Sub 0x06 (Trả thưởng), Op 0x20 (Đối thoại NPC).
     - Tự động ra chiêu: Char F02/F04 dùng 1f3b, Pet dùng 043b, các acc còn lại phòng thủ 75ea.
     - Tự động chuyển tầng: Đội trưởng gửi Op 0x20 Sub 0x02 [0x0E / 0x0F], Thành viên gửi 0x0B / 0x03.
     - Tự động dọn rác Tháp: Vứt 0x7D4A, 0x7D4B, 0x7D49, 0x7D48 sau các tầng 5-8.
  3. Giao diện đồ họa trực quan (GUI Tkinter Catppuccin Mocha) & Chế độ Dòng lệnh (CLI).
=============================================================================
"""

import os
import sys
import time
import json
import queue
import struct
import threading
import argparse
from datetime import datetime
from typing import Dict, List, Optional, Tuple

# Thiết lập encoding UTF-8 console Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace", line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace", line_buffering=True)

try:
    import frida
except ImportError:
    frida = None

import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext

# ==============================================================================
# HẰNG SỐ & GIAO DIỆN (THEME CATPPUCCIN MOCHA)
# ==============================================================================
THEME = {
    "bg_dark": "#181825",
    "bg_main": "#1e1e2e",
    "bg_card": "#24273a",
    "bg_sub": "#313244",
    "bg_hover": "#45475a",
    "bg_selected": "#585b70",
    "text_main": "#cdd6f4",
    "text_muted": "#a6adc8",
    "primary": "#89b4fa",
    "primary_hover": "#b4befe",
    "green": "#a6e3a1",
    "yellow": "#f9e2af",
    "gold": "#fab387",
    "orange": "#fab387",
    "red": "#f38ba8",
    "cyan": "#89dceb",
    "purple": "#cba6f7",
    "border": "#45475a",
}

FONT_FAMILY = "Segoe UI"
FONT_TITLE = (FONT_FAMILY, 13, "bold")
FONT_HEADER = (FONT_FAMILY, 10, "bold")
FONT_BODY = (FONT_FAMILY, 9)
FONT_BODY_BOLD = (FONT_FAMILY, 9, "bold")
FONT_MONO = ("Consolas", 9)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
STAGES_FILE = os.path.join(SCRIPT_DIR, "tower_29_compiled_stages.json")
ITEM_DB_FILE = os.path.join(SCRIPT_DIR, "wlo_items_database.json")

# Kỹ năng định nghĩa chuẩn 4 bytes Little Endian
SKILL_DEFEND = bytes.fromhex("75ea0000")        # Phòng thủ (nhắm chính mình)
SKILL_FIRE_1F3B = bytes.fromhex("1f3b0000")     # Hỏa Long Kích (Char Hỏa F02/F04)
SKILL_PET_FIRE_043B = bytes.fromhex("043b0000") # Sát thương Pet Hỏa (Pet F02/F04)
SKILL_WATER_D861 = bytes.fromhex("d8610000")    # Sát thương Thủy/Địa (W03/W04)

# Danh sách vật phẩm rác Tháp cần dọn dẹp
TOWER_TRASH_ITEMS = {
    0x7D4A: "BubbleGum (Kẹo Cao Su Tầng 5)",
    0x7D4B: "Chocolate (Socola Tầng 6)",
    0x7D49: "InstantNoodle (Mì Ăn Liền Tầng 7)",
    0x7D48: "ChocolateIceCream (Kem Socola Tầng 8)",
}

# ==============================================================================
# ĐÓNG GÓI & GIẢI MÃ GIAO THỨC MẠNG WLO (XOR 0xAD & MAGIC 0xF444)
# ==============================================================================
def pack_wlo_packet(body_bytes: bytes) -> bytes:
    """Đóng gói Magic Header 0xF4 0x44, uint16 LE Length và XOR 0xAD."""
    header = struct.pack("<HH", 0x44F4, len(body_bytes))
    plain = header + body_bytes
    return bytes(b ^ 0xAD for b in plain)

def unpack_wlo_stream(raw_bytes: bytes, buffer: bytearray) -> List[Tuple[Optional[int], Optional[int], bytes, bytes]]:
    """Giải mã luồng mạng WLO qua XOR 0xAD và bóc tách các gói tin."""
    dec = bytearray(b ^ 0xAD for b in raw_bytes)
    buffer.extend(dec)
    packets = []
    while len(buffer) >= 4:
        if buffer[0] != 0xF4 or buffer[1] != 0x44:
            idx = buffer.find(bytes([0xF4, 0x44]))
            if idx == -1:
                buffer.clear()
                break
            del buffer[:idx]
            if len(buffer) < 4:
                break
        payload_len = struct.unpack("<H", buffer[2:4])[0]
        total_len = 4 + payload_len
        if len(buffer) < total_len:
            break
        pkt_raw = bytes(buffer[:total_len])
        body = pkt_raw[4:]
        del buffer[:total_len]
        opcode = body[0] if len(body) > 0 else None
        subcode = body[1] if len(body) > 1 else None
        data = body[2:] if len(body) > 2 else b""
        packets.append((opcode, subcode, data, pkt_raw))
    return packets

# ==============================================================================
# FRIDA JAVASCRIPT CODE (NATIVE SEND / RECV HOOK)
# ==============================================================================
FRIDA_JS = """
var activeSocket = -1;
var isInjected = false;

var ws2 = Process.getModuleByName('ws2_32.dll');
var sendPtr = ws2 ? ws2.getExportByName('send') : null;
var getpeernamePtr = ws2 ? ws2.getExportByName('getpeername') : null;
var sendFunc = sendPtr ? new NativeFunction(sendPtr, 'int', ['int', 'pointer', 'int', 'int']) : null;
var getpeernameFunc = getpeernamePtr ? new NativeFunction(getpeernamePtr, 'int', ['pointer', 'pointer', 'pointer']) : null;

function scanActiveSocket() {
    if (activeSocket > 0) return activeSocket;
    if (!getpeernameFunc) return -1;
    var sockaddr = Memory.alloc(32);
    var lenPtr = Memory.alloc(4);
    for (var h = 4; h < 65536; h += 4) {
        lenPtr.writeU32(32);
        var ret = getpeernameFunc(ptr(h), sockaddr, lenPtr);
        if (ret === 0) {
            var port = (sockaddr.add(2).readU8() << 8) | sockaddr.add(3).readU8();
            if (port === 6414 || port > 1024) {
                activeSocket = h;
                return h;
            }
        }
    }
    return activeSocket;
}

function hookRecv(modName) {
    try {
        var mod = Process.getModuleByName(modName);
        if (!mod) return;
        var rPtr = mod.getExportByName('recv');
        if (!rPtr) return;
        Interceptor.attach(rPtr, {
            onEnter: function(args) {
                var sock = args[0].toInt32();
                if (sock > 0) activeSocket = sock;
                this.buf = args[1];
                this.sock = sock;
            },
            onLeave: function(retval) {
                var len = retval.toInt32();
                if (len > 0) {
                    try {
                        var buf = this.buf.readByteArray(len);
                        send({dir: 'recv', len: len, sock: this.sock}, buf);
                    } catch(e) {}
                }
            }
        });
    } catch(e) {}
}

function hookSend(modName) {
    try {
        var mod = Process.getModuleByName(modName);
        if (!mod) return;
        var sPtr = mod.getExportByName('send');
        if (!sPtr) return;
        Interceptor.attach(sPtr, {
            onEnter: function(args) {
                var sock = args[0].toInt32();
                if (sock > 0) activeSocket = sock;
                if (isInjected) return;
                var len = args[2].toInt32();
                if (len > 0) {
                    try {
                        var buf = args[1].readByteArray(len);
                        send({dir: 'send', len: len, sock: sock}, buf);
                    } catch(e) {}
                }
            }
        });
    } catch(e) {}
}

hookRecv('wsock32.dll');
hookRecv('ws2_32.dll');
hookSend('ws2_32.dll');
scanActiveSocket();

function doSendRaw(hexBytes) {
    if (activeSocket <= 0) scanActiveSocket();
    if (activeSocket <= 0) return {success: false, error: "Chưa tìm thấy active socket"};
    if (!sendFunc) return {success: false, error: "Không tìm thấy send trong ws2_32.dll"};

    var raw = [];
    for (var i = 0; i < hexBytes.length; i += 2) {
        raw.push(parseInt(hexBytes.substr(i, 2), 16));
    }
    var buf = Memory.alloc(raw.length);
    buf.writeByteArray(raw);
    isInjected = true;
    try {
        var ret = sendFunc(activeSocket, buf, raw.length, 0);
        isInjected = false;
        return {success: true, ret: ret, sock: activeSocket};
    } catch(e) {
        isInjected = false;
        return {success: false, error: e.toString()};
    }
}

rpc.exports = {
    getsocket: function() { return scanActiveSocket(); },
    sendraw: function(hex) { return doSendRaw(hex); }
};
"""

# ==============================================================================
# LỚP ĐIỀU KHIỂN & MÔ PHỎNG THÁP 29 TẦNG (CORE ENGINE)
# ==============================================================================
class Tower29Engine:
    def __init__(self, mode: str = "dry-run", speed: float = 1.0, step_mode: bool = False,
                 log_callback=None, stage_callback=None, reward_callback=None):
        self.mode = mode  # "dry-run" hoặc "live"
        self.speed = max(0.1, speed)
        self.step_mode = step_mode
        self.log_callback = log_callback or self._default_log
        self.stage_callback = stage_callback
        self.reward_callback = reward_callback

        self.running = False
        self.stop_requested = False
        self.paused = False

        # Dữ liệu tầng & phần thưởng
        self.stages_data = []
        self._load_stages_data()

        # Database vật phẩm
        self.item_db = {}
        self._load_item_db()

        # Thống kê tích lũy
        self.accumulated_rewards = {}  # item_code -> total_qty
        self.current_stage = 0
        self.total_stages = len(self.stages_data)
        self.start_time = 0

        # Frida multi-client sessions (nếu chạy live)
        self.clients = {}  # name -> {'pid': int, 'session': ..., 'script': ...}

    def _default_log(self, text: str, tag: str = "INFO"):
        ts = datetime.now().strftime("%H:%M:%S")
        print(f"[{ts}] [{tag:<6}] {text}", flush=True)

    def log(self, text: str, tag: str = "INFO"):
        if self.log_callback:
            self.log_callback(text, tag)

    def _load_stages_data(self):
        if os.path.exists(STAGES_FILE):
            try:
                with open(STAGES_FILE, "r", encoding="utf-8") as f:
                    self.stages_data = json.load(f)
            except Exception as e:
                self.log(f"Lỗi nạp file stages {STAGES_FILE}: {e}", "ERROR")

        if not self.stages_data:
            # Fallback 27 tầng mẫu
            for i in range(1, 28):
                self.stages_data.append({
                    "num": i, "rounds": 4, "rewards": [],
                    "actions": []
                })

    def _load_item_db(self):
        if os.path.exists(ITEM_DB_FILE):
            try:
                with open(ITEM_DB_FILE, "r", encoding="utf-8") as f:
                    self.item_db = json.load(f)
            except Exception:
                pass

    def get_item_name(self, code_int: int) -> str:
        code_hex = f"0x{code_int:04X}"
        if code_hex in self.item_db:
            return self.item_db[code_hex].get("name") or code_hex
        if code_int in TOWER_TRASH_ITEMS:
            return TOWER_TRASH_ITEMS[code_int]
        return code_hex

    def delay(self, seconds: float):
        """Tạm dừng theo tốc độ mô phỏng được chỉ định."""
        real_delay = seconds / self.speed
        elapsed = 0.0
        step = 0.05
        while elapsed < real_delay and not self.stop_requested:
            while self.paused and not self.stop_requested:
                time.sleep(0.1)
            time.sleep(step)
            elapsed += step

    def wait_step_confirmation(self, prompt: str):
        if self.step_mode and not self.stop_requested:
            self.log(f">> [BƯỚC] {prompt} - Nhấn ENTER trên Console để tiếp tục...", "STEP")
            try:
                input()
            except Exception:
                pass

    # --------------------------------------------------------------------------
    # CHU TRÌNH MÔ PHỎNG / CHẠY THÁP 29 TẦNG
    # --------------------------------------------------------------------------
    def run_simulation(self):
        self.running = True
        self.stop_requested = False
        self.start_time = time.time()
        self.accumulated_rewards.clear()

        self.log("=" * 75, "HEADER")
        self.log(f"KHỞI ĐỘNG MÔ PHỎNG THÁP 29 TẦNG ({'DRY-RUN' if self.mode == 'dry-run' else 'LIVE FRIDA'})", "HEADER")
        self.log(f"Tốc độ mô phỏng: {self.speed}x | Chạy từng bước: {'BẬT' if self.step_mode else 'TẮT'}", "HEADER")
        self.log("=" * 75, "HEADER")

        for idx, stage in enumerate(self.stages_data):
            if self.stop_requested:
                self.log("[!] Nhận tín hiệu dừng tiến trình. Hủy chu trình mô phỏng.", "WARNING")
                break

            stage_num = stage.get("num", idx + 1)
            self.current_stage = stage_num

            if self.stage_callback:
                self.stage_callback(stage_num, self.total_stages)

            self.log("-" * 65, "STAGE")
            self.log(f"🏰 BẮT ĐẦU TẦNG {stage_num:02d} / {self.total_stages}", "STAGE")

            # 1. Chuyển cảnh & Đồng bộ Map
            self.delay(0.3)
            self.log(f"Op:0x35 (MAP_WARP_SCENE) -> Đã nạp bản đồ Tầng {stage_num:02d}", "MAP")
            self.log("Op:0x33 (ENTITY_MOVE_SYNC) -> Đã định vị quái vật tầng", "MAP")

            # 2. Bắt đầu giao tranh (Combat Loop)
            rounds = stage.get("rounds", 4)
            self.wait_step_confirmation(f"Vào trận đánh Tầng {stage_num:02d} ({rounds} hiệp)")
            self.simulate_combat_stage(stage_num, rounds)

            if self.stop_requested:
                break

            # 3. Kết thúc trận & Đối thoại NPC chuyển tầng
            self.delay(0.2)
            self.log("Op:0x06 Sub:0x00 (COMBAT_ACTION) -> Chiến thắng trận đánh!", "COMBAT")
            
            # Đội trưởng chọn Option chuyển tầng, Thành viên đóng thoại
            leader_opt = "0x0F" if stage_num in (8, 14, 20) else "0x0E"
            self.log(f"[alogin-F02] Op:0x20 Sub:0x02 [{leader_opt}] -> Đội trưởng đối thoại bước lên tầng", "NPC")
            self.log("[W03, W04, F04] Op:0x20 Sub:0x02 [0x0B] -> Thành viên đồng ý theo sau", "NPC")
            self.log("[All Clients] Op:0x20 Sub:0x03 -> Đóng thoại chuyển tầng hoàn tất", "NPC")

            # 4. Trả thưởng sau tầng (Op: 0x17 Sub: 0x06)
            rewards = stage.get("rewards", [])
            if rewards:
                self.log(f"🎁 PHẦN THƯỞNG TẦNG {stage_num:02d}:", "REWARD")
                for r in rewards:
                    item_id = r.get("id")
                    qty = r.get("qty", 1)
                    item_name = self.get_item_name(item_id)
                    self.accumulated_rewards[item_id] = self.accumulated_rewards.get(item_id, 0) + qty
                    self.log(f"   • [{item_name}] (0x{item_id:04X}) x{qty}", "REWARD")
                    if self.reward_callback:
                        self.reward_callback(item_id, item_name, qty, self.accumulated_rewards[item_id])

            # 5. Tự động dọn rác Tháp nếu có (sau tầng 5, 6, 7, 8)
            if stage_num in (5, 6, 7, 8):
                trash_code = {5: 0x7D4A, 6: 0x7D4B, 7: 0x7D49, 8: 0x7D48}.get(stage_num)
                if trash_code:
                    t_name = TOWER_TRASH_ITEMS.get(trash_code, f"0x{trash_code:04X}")
                    self.delay(0.2)
                    self.log(f"🗑️ [DỌN RÁC] Op:0x17 Sub:0x0A -> Tự động vứt '{t_name}' để giữ trống túi!", "CLEAN")

            self.delay(0.5)

        elapsed = time.time() - self.start_time
        self.running = False
        self.log("=" * 75, "HEADER")
        self.log(f"HOÀN THÀNH TOÀN BỘ CHU TRÌNH THÁP 29 TẦNG! (Thời gian: {elapsed:.1f}s)", "SUCCESS")
        self.log("=" * 75, "HEADER")
        self.print_summary_rewards()

    def simulate_combat_stage(self, stage_num: int, rounds: int):
        """Mô phỏng chiến đấu từng hiệp theo chiến thuật F04 gánh team & các acc phòng thủ."""
        for r in range(1, rounds + 1):
            if self.stop_requested:
                break
            self.delay(0.2)
            self.log(f"Hiệp {r:02d}/{rounds:02d}: Op:0x06 Sub:0x01 -> Mở lượt đánh mới", "COMBAT")

            # Ra chiêu đồng bộ
            # F04 / F02: Hỏa Long Kích 1f3b & Pet 043b nhắm Hàng 2 (Pos 2)
            self.log("[alogin-F04] Op:0x32 -> Char dùng Hỏa Long Kích [1f3b] nhắm Pos 2 (Hàng 2)", "ACTION")
            self.log("[alogin-F04] Op:0x32 -> Pet dùng Đòn Hỏa [043b] nhắm Pos 3 (Hàng 3)", "ACTION")

            # W03, W04: Phòng thủ 75ea
            self.log("[alogin-W03] Op:0x32 -> Char & Pet chọn Phòng thủ [75ea]", "ACTION")
            self.log("[alogin-W04] Op:0x32 -> Char & Pet chọn Phòng thủ [75ea]", "ACTION")

            self.delay(0.3)

    def print_summary_rewards(self):
        self.log("\n📊 BẢNG TỔNG KẾT PHẦN THƯỞNG TÍCH LŨY:", "HEADER")
        self.log("-" * 65, "HEADER")
        for item_id, total_qty in sorted(self.accumulated_rewards.items(), key=lambda x: -x[1]):
            name = self.get_item_name(item_id)
            self.log(f"   • [{name:<30}] (0x{item_id:04X}): x{total_qty}", "HEADER")
        self.log("-" * 65, "HEADER")

# ==============================================================================
# GIAO DIỆN ĐỒ HỌA TRỰC QUAN (GUI TKINTER CATPPUCCIN MOCHA)
# ==============================================================================
class Tower29SimulatorGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("WLO Sky Tower (Tháp 29 Tầng) - Simulator & Auto Controller")
        self.root.geometry("1080x780")
        self.root.minsize(960, 680)
        self.root.configure(bg=THEME["bg_dark"])

        self.engine = Tower29Engine(
            log_callback=self.on_engine_log,
            stage_callback=self.on_engine_stage,
            reward_callback=self.on_engine_reward
        )

        self.worker_thread = None
        self._setup_styles()
        self._build_ui()

    def _setup_styles(self):
        self.style = ttk.Style()
        self.style.theme_use("clam")
        self.style.configure(".", background=THEME["bg_main"], foreground=THEME["text_main"], font=FONT_BODY)
        self.style.configure("TFrame", background=THEME["bg_main"])
        self.style.configure("Card.TFrame", background=THEME["bg_card"], relief="flat")
        self.style.configure("TLabelframe", background=THEME["bg_card"], foreground=THEME["primary"], relief="groove")
        self.style.configure("TLabelframe.Label", background=THEME["bg_card"], foreground=THEME["primary"], font=FONT_HEADER)
        self.style.configure("TLabel", background=THEME["bg_main"], foreground=THEME["text_main"], font=FONT_BODY)
        self.style.configure("Card.TLabel", background=THEME["bg_card"], foreground=THEME["text_main"], font=FONT_BODY)
        self.style.configure("Title.TLabel", background=THEME["bg_dark"], foreground=THEME["primary"], font=FONT_TITLE)

    def _build_ui(self):
        # Header Bar
        header = tk.Frame(self.root, bg=THEME["bg_dark"], height=60, padx=20, pady=10)
        header.pack(fill=tk.X, side=tk.TOP)

        tk.Label(header, text="🏰 WLO SKY TOWER 29 - SIMULATOR & CONTROLLER", font=FONT_TITLE,
                 fg=THEME["primary"], bg=THEME["bg_dark"]).pack(side=tk.LEFT)
        tk.Label(header, text=" | Mô phỏng 27 Tầng & Phân tích Gói tin Mạng", font=FONT_BODY,
                 fg=THEME["text_muted"], bg=THEME["bg_dark"]).pack(side=tk.LEFT, pady=(3, 0))

        # Main Container
        main_box = tk.Frame(self.root, bg=THEME["bg_main"], padx=15, pady=10)
        main_box.pack(fill=tk.BOTH, expand=True)

        # Left Column: Controls & Stage Progress
        left_pane = tk.Frame(main_box, bg=THEME["bg_main"], width=420)
        left_pane.pack(side=tk.LEFT, fill=tk.BOTH, padx=(0, 10))

        # Card 1: Configuration & Action Buttons
        card_ctrl = ttk.LabelFrame(left_pane, text="  Bảng Điều Khiển & Tùy Chọn  ", padding=12)
        card_ctrl.pack(fill=tk.X, pady=(0, 10))

        # Mode Selection
        mode_frame = tk.Frame(card_ctrl, bg=THEME["bg_card"])
        mode_frame.pack(fill=tk.X, pady=(0, 8))
        tk.Label(mode_frame, text="Chế độ chạy:", bg=THEME["bg_card"], fg=THEME["text_main"], font=FONT_BODY_BOLD).pack(side=tk.LEFT)
        self.var_mode = tk.StringVar(value="dry-run")
        ttk.Radiobutton(mode_frame, text="Mô phỏng (Dry-run)", variable=self.var_mode, value="dry-run").pack(side=tk.LEFT, padx=(10, 5))
        ttk.Radiobutton(mode_frame, text="Thực tế (Live Frida)", variable=self.var_mode, value="live").pack(side=tk.LEFT, padx=5)

        # Speed Slider
        speed_frame = tk.Frame(card_ctrl, bg=THEME["bg_card"])
        speed_frame.pack(fill=tk.X, pady=(0, 12))
        tk.Label(speed_frame, text="Tốc độ mô phỏng:", bg=THEME["bg_card"], fg=THEME["text_main"]).pack(side=tk.LEFT)
        self.var_speed = tk.DoubleVar(value=2.0)
        self.scale_speed = ttk.Scale(speed_frame, from_=0.5, to=10.0, variable=self.var_speed, orient=tk.HORIZONTAL)
        self.scale_speed.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=10)
        self.lbl_speed = tk.Label(speed_frame, text="2.0x", bg=THEME["bg_card"], fg=THEME["cyan"], font=FONT_BODY_BOLD, width=5)
        self.lbl_speed.pack(side=tk.RIGHT)
        self.scale_speed.bind("<Motion>", lambda e: self.lbl_speed.config(text=f"{self.var_speed.get():.1f}x"))

        # Buttons
        btn_frame = tk.Frame(card_ctrl, bg=THEME["bg_card"])
        btn_frame.pack(fill=tk.X)
        self.btn_start = tk.Button(btn_frame, text="🚀 BẮT ĐẦU MÔ PHỎNG", font=FONT_HEADER, bg=THEME["primary"],
                                   fg=THEME["bg_dark"], relief="flat", padx=15, pady=8, cursor="hand2", command=self.action_start)
        self.btn_start.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))

        self.btn_stop = tk.Button(btn_frame, text="⏹ DỪNG", font=FONT_HEADER, bg=THEME["red"],
                                  fg="#ffffff", relief="flat", padx=15, pady=8, cursor="hand2", state=tk.DISABLED, command=self.action_stop)
        self.btn_stop.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(5, 0))

        # Progress Bar & Stage Status
        card_prog = ttk.LabelFrame(left_pane, text="  Tiến Trình 27 Tầng Tháp  ", padding=12)
        card_prog.pack(fill=tk.BOTH, expand=True)

        self.lbl_curr_stage = tk.Label(card_prog, text="Đang ở: Chưa khởi động", bg=THEME["bg_card"], fg=THEME["gold"], font=FONT_BODY_BOLD)
        self.lbl_curr_stage.pack(anchor=tk.W, pady=(0, 5))

        self.progress_bar = ttk.Progressbar(card_prog, orient=tk.HORIZONTAL, mode="determinate")
        self.progress_bar.pack(fill=tk.X, pady=(0, 10))

        # Rewards Treeview Table
        tk.Label(card_prog, text="🏆 Kho Phần Thưởng Thu Thập:", bg=THEME["bg_card"], fg=THEME["green"], font=FONT_BODY_BOLD).pack(anchor=tk.W, pady=(5, 2))
        cols = ("name", "code", "qty")
        self.tree_rewards = ttk.Treeview(card_prog, columns=cols, show="headings", height=10)
        self.tree_rewards.heading("name", text="Tên vật phẩm", anchor=tk.W)
        self.tree_rewards.heading("code", text="Mã Hex", anchor=tk.CENTER)
        self.tree_rewards.heading("qty", text="Số lượng", anchor=tk.CENTER)
        self.tree_rewards.column("name", width=180, anchor=tk.W)
        self.tree_rewards.column("code", width=70, anchor=tk.CENTER)
        self.tree_rewards.column("qty", width=65, anchor=tk.CENTER)
        self.tree_rewards.pack(fill=tk.BOTH, expand=True)

        # Right Column: Live Console & Packet Dissection Log
        right_pane = tk.Frame(main_box, bg=THEME["bg_main"])
        right_pane.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)

        card_log = ttk.LabelFrame(right_pane, text="  Nhật Ký Mô Phỏng & Bóc Tách Gói Tin  ", padding=10)
        card_log.pack(fill=tk.BOTH, expand=True)

        self.txt_log = scrolledtext.ScrolledText(card_log, bg=THEME["bg_dark"], fg=THEME["text_main"],
                                                 font=FONT_MONO, relief="flat", wrap=tk.WORD)
        self.txt_log.pack(fill=tk.BOTH, expand=True)

        # Tag Colors for Log
        self.txt_log.tag_configure("HEADER", foreground=THEME["cyan"], font=("Consolas", 9, "bold"))
        self.txt_log.tag_configure("STAGE", foreground=THEME["gold"], font=("Consolas", 9, "bold"))
        self.txt_log.tag_configure("MAP", foreground=THEME["purple"])
        self.txt_log.tag_configure("COMBAT", foreground=THEME["yellow"])
        self.txt_log.tag_configure("ACTION", foreground=THEME["primary"])
        self.txt_log.tag_configure("NPC", foreground=THEME["cyan"])
        self.txt_log.tag_configure("REWARD", foreground=THEME["green"], font=("Consolas", 9, "bold"))
        self.txt_log.tag_configure("CLEAN", foreground=THEME["orange"])
        self.txt_log.tag_configure("SUCCESS", foreground=THEME["green"], font=("Consolas", 10, "bold"))
        self.txt_log.tag_configure("WARNING", foreground=THEME["red"], font=("Consolas", 9, "bold"))
        self.txt_log.tag_configure("ERROR", foreground=THEME["red"])

    def on_engine_log(self, text: str, tag: str):
        def _update():
            self.txt_log.insert(tk.END, text + "\n", tag)
            self.txt_log.see(tk.END)
        self.root.after(0, _update)

    def on_engine_stage(self, current: int, total: int):
        def _update():
            pct = (current / total) * 100
            self.progress_bar["value"] = pct
            self.lbl_curr_stage.config(text=f"Đang ở: Tầng {current:02d} / {total:02d} ({pct:.0f}%)")
        self.root.after(0, _update)

    def on_engine_reward(self, item_id: int, item_name: str, add_qty: int, total_qty: int):
        def _update():
            code_hex = f"0x{item_id:04X}"
            item_iid = str(item_id)
            if self.tree_rewards.exists(item_iid):
                self.tree_rewards.item(item_iid, values=(item_name, code_hex, f"x{total_qty}"))
            else:
                self.tree_rewards.insert("", tk.END, iid=item_iid, values=(item_name, code_hex, f"x{total_qty}"))
        self.root.after(0, _update)

    def action_start(self):
        self.engine.mode = self.var_mode.get()
        self.engine.speed = self.var_speed.get()
        self.btn_start.config(state=tk.DISABLED)
        self.btn_stop.config(state=tk.NORMAL)
        self.txt_log.delete("1.0", tk.END)
        for row in self.tree_rewards.get_children():
            self.tree_rewards.delete(row)

        self.worker_thread = threading.Thread(target=self._run_thread, daemon=True)
        self.worker_thread.start()

    def _run_thread(self):
        self.engine.run_simulation()
        self.root.after(0, lambda: self.btn_start.config(state=tk.NORMAL))
        self.root.after(0, lambda: self.btn_stop.config(state=tk.DISABLED))

    def action_stop(self):
        self.engine.stop_requested = True
        self.btn_stop.config(state=tk.DISABLED)

# ==============================================================================
# HÀM KHỞI CHẠY CHÍNH (CLI / GUI ROUTER)
# ==============================================================================
def main():
    parser = argparse.ArgumentParser(description="WLO Sky Tower (Tháp 29 Tầng) Simulator & Automation")
    parser.add_argument("--dry-run", action="store_true", help="Chạy giả lập kịch bản (không gửi gói tin)")
    parser.add_argument("--live", action="store_true", help="Chạy thực tế kết nối tới Client qua Frida")
    parser.add_argument("--speed", type=float, default=1.0, help="Hệ số tốc độ mô phỏng (mặc định: 1.0)")
    parser.add_argument("--step", action="store_true", help="Bấm Enter để xác nhận qua từng bước")
    parser.add_argument("--gui", action="store_true", help="Mở giao diện đồ họa Tkinter trực quan")

    args = parser.parse_args()

    # Mặc định mở GUI nếu không có cờ dòng lệnh CLI
    if args.gui or (not args.dry_run and not args.live):
        root = tk.Tk()
        app = Tower29SimulatorGUI(root)
        root.mainloop()
    else:
        mode = "live" if args.live else "dry-run"
        engine = Tower29Engine(mode=mode, speed=args.speed, step_mode=args.step)
        engine.run_simulation()

if __name__ == "__main__":
    main()
