#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WLO AUTO SKY TOWER 29 - QUẢN LÝ LEO THÁP 29 TẦNG TỰ ĐỘNG (LIVE FRIDA)
=====================================================================
Ứng dụng đồ họa tự động hóa trực tiếp qua Frida cho Tháp 29 Tầng (Sky Tower),
hỗ trợ linh hoạt từ 1 đến 4 tài khoản (Solo hoặc Tổ đội 4 acc: Wi01, F04, W03, W04):

Tính năng chính:
1. Kết nối Frida Hook thực tế (ws2_32.dll send/recv + đọc RAM túi đồ & Pet) cho 1-4 cửa sổ game.
2. Tích hợp Tự Động Tổ Đội (Auto-Party Op 0x0D):
   - Chọn Đội trưởng (Leader), tự nhận diện & lưu Char ID (wlo_known_chars.json).
   - Auto-Accept 100% khi nhận lời mời / xin vào nhóm (0D 03 01) và nhường đội trưởng (0D 0A 03).
   - Nút Lập Tổ Đội Nhanh, Rời/Giải Tán Đội, và tùy chọn tự lập đủ nhóm trước khi leo Tháp.
3. Lưới theo dõi trực quan 29 tầng (T01 -> T29), cho phép chọn tầng bắt đầu & tầng đổi chiến thuật.
3. Chiến thuật chuẩn Tháp 29 (từ tower_29_combat_logic.md & wlo_tower_29_combat_controller.py):
   - Giai đoạn 1 (Tầng 01 -> 21): Carry (F04/F02) đánh chủ lực (1f3b / 043b), các acc phụ Thủ (75ea).
     * Lượt 1: Char nhắm Hàng 2 (Pos 2: 0102 -> Pos 6: 0202), Pet nhắm Hàng 3 (Pos 3: 0103 -> Pos 7: 0203).
     * Lượt 2+: Quét quái còn sống theo ưu tiên [0102, 0202, 0103, 0203, 0101, 0201, 0104, 0204].
   - Giai đoạn 2 (Tầng 22 -> 29): Toàn đội tổng lực tấn công (cấu hình riêng từng acc ngay trên GUI).
   - Tự bóc tách lưới quái & hàng nhân vật từ S->C Op:0x0B Sub:0xFA, cập nhật quái sống/chết thời gian thực
     qua Op:0x35 Sub:0x05/0x03 và Op:0x0B Sub:0x01.
4. Tùy chọn Bật/Tắt chế độ tự động dọn 4 món rác Tháp sau mỗi trận (0x7D4A BubbleGum, 0x7D4B Chocolate,
   0x7D49 InstantNoodle, 0x7D48 ChocolateIceCream) bằng quét RAM + gói 2 bước an toàn (17 03 + 17 7C).
5. Tự động xuất chiến lại Pet (13 01 [PetID 4B LE]) nếu Pet hết máu/thu hồi sau trận (qua readPetInfo RAM).
6. Tùy chọn đóng/chuyển thoại sau mỗi tầng.
"""

import os
import sys
import time
import json
import random
import struct
import threading
from datetime import datetime

# GUI Tkinter
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext

# Thiết lập encoding UTF-8 console Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")

try:
    import frida
except ImportError:
    frida = None

# ==============================================================================
# HẰNG SỐ & GIAO DIỆN DARK THEME (CATPPUCCIN MACCHIATO)
# ==============================================================================
TOTAL_FLOORS = 29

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
    "magenta": "#f5c2e7",
    "purple": "#cba6f7",
    "border": "#45475a",
}

FONT_FAMILY = "Segoe UI"
FONT_TITLE = (FONT_FAMILY, 13, "bold")
FONT_HEADER = (FONT_FAMILY, 10, "bold")
FONT_BODY = (FONT_FAMILY, 9)
FONT_BODY_BOLD = (FONT_FAMILY, 9, "bold")
FONT_MONO = ("Consolas", 9)
FONT_MONO_SMALL = ("Consolas", 8)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# Tự động nạp wlo_items_database.json
ITEM_DB = {}
for _db_candidate in (
    os.path.join(SCRIPT_DIR, "wlo_items_database.json"),
    os.path.join(os.path.dirname(SCRIPT_DIR), "inventory_management", "wlo_items_database.json"),
    os.path.join(os.path.dirname(os.path.dirname(SCRIPT_DIR)), "wlo_items_database.json"),
):
    if os.path.exists(_db_candidate):
        try:
            with open(_db_candidate, "r", encoding="utf-8") as _f:
                ITEM_DB = json.load(_f)
            break
        except Exception:
            pass

# 4 vật phẩm rác Tháp 29 tầng (r5, r6, r7, r8)
TOWER_TRASH_ITEMS = {
    0x7D4A: "BubbleGum (Tầng 5)",
    0x7D4B: "Chocolate (Tầng 6)",
    0x7D49: "InstantNoodle (Tầng 7)",
    0x7D48: "ChocolateIceCream (Tầng 8)",
}

# Database Char ID mặc định & file lưu chung (đồng bộ với wlo_party_gui.py)
KNOWN_CHARS_FILE = os.path.join(os.path.dirname(SCRIPT_DIR), "party_and_combat", "wlo_known_chars.json")
DEFAULT_KNOWN_CHARS = {
    "aloginf02": 0x00002EC8,
    "alogin-f02": 0x00002EC8,
    "f02": 0x00002EC8,
    "alogin-f04": 0x00002ECB,
    "f04": 0x00002ECB,
    "alogin-w03": 0x00002EE3,
    "w03": 0x00002EE3,
    "alogin-w04": 0x00002EE4,
    "w04": 0x00002EE4,
}


def load_known_chars() -> dict:
    chars = dict(DEFAULT_KNOWN_CHARS)
    for path in (KNOWN_CHARS_FILE, os.path.join(SCRIPT_DIR, "wlo_known_chars.json")):
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                for k, v in data.items():
                    if isinstance(v, str) and v.lower().startswith("0x"):
                        chars[k.lower()] = int(v, 16)
                    elif isinstance(v, int):
                        chars[k.lower()] = v
            except Exception:
                pass
    return chars


def save_known_chars(chars: dict):
    try:
        os.makedirs(os.path.dirname(KNOWN_CHARS_FILE), exist_ok=True)
        out = {k: f"0x{v:08X}" for k, v in chars.items() if v}
        with open(KNOWN_CHARS_FILE, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=4, ensure_ascii=False)
    except Exception:
        pass


def parse_char_id_text(text: str):
    s = (text or "").strip().lower()
    if not s:
        return None
    try:
        return int(s, 16) if s.startswith("0x") else (int(s, 16) if any(c in s for c in "abcdef") else int(s))
    except ValueError:
        return None

# Cấu hình mặc định nhận diện theo tên tiến trình
# LƯU Ý GIAO THỨC WLO (đã xác minh từ live_packet_log.txt & 0BFA):
#   - Slot 04 (cột sau)  = Nhân vật (Char): bgdF02 dùng c53a, bgdF04 dùng 043b, W03/W04 T22+ dùng 092f
#   - Slot 03 (cột trước) = Pet (Thú cưng): bgdF02 & bgdF04 dùng 1f3b, W03/W04 T22+ dùng fb2a
#   - Hàng (row 1..4) sẽ được TỰ ĐỘNG nhận diện 100% từ bản ghi đầu tiên (Rec 0) của gói S->C 0B FA mỗi trận!
DEFAULT_PROFILES = {
    "f02":  {"role": "Carry", "row": 2, "p1_char": "c53a", "p1_pet": "1f3b", "p2_char": "c53a", "p2_pet": "1f3b", "pet_id": 14081},
    "f04":  {"role": "Carry", "row": 3, "p1_char": "043b", "p1_pet": "1f3b", "p2_char": "043b", "p2_pet": "1f3b", "pet_id": 14081},
    "w03":  {"role": "Sub",   "row": 4, "p1_char": "75ea", "p1_pet": "75ea", "p2_char": "092f", "p2_pet": "fb2a", "pet_id": 14242},
    "w04":  {"role": "Sub",   "row": 1, "p1_char": "75ea", "p1_pet": "75ea", "p2_char": "092f", "p2_pet": "fb2a", "pet_id": 14242},
    "wi01": {"role": "Sub",   "row": 1, "p1_char": "75ea", "p1_pet": "75ea", "p2_char": "2c2b", "p2_pet": "2b2b", "pet_id": 14609},
}

# Hàng đợi ưu tiên mục tiêu khớp hoàn toàn với live_packet_log.txt (Tầng 2, 3, 4)
PRIORITY_QUEUE = ["0202", "0102", "0203", "0103", "0201", "0101", "0204", "0104"]
F02_CHAR_PRIORITY = ["0201", "0101", "0204", "0104", "0202", "0102", "0203", "0103"]
F04_CHAR_PRIORITY = ["0202", "0102", "0203", "0103", "0201", "0101", "0204", "0104"]
CARRY_PET_PRIORITY = ["0203", "0103", "0202", "0102", "0204", "0104", "0201", "0101"]

# Bảng ánh xạ toàn bộ 29 tầng Tháp Sky Tower (xác minh từ live_packet_log.txt, 2136 & session2):
# Map ID -> (Số tầng 1..29, Warp Portal ID lên tầng kế tiếp: "0200" hoặc "0100")
TOWER_MAP_INFO = {
    0x2739: (1,  "0200"),  # Tầng 01 (10041)
    0x273A: (2,  "0200"),  # Tầng 02 (10042)
    0x273B: (3,  "0200"),  # Tầng 03 (10043)
    0x273C: (4,  "0200"),  # Tầng 04 (10044)
    0x273D: (5,  "0200"),  # Tầng 05 (10045)
    0x273E: (6,  "0200"),  # Tầng 06 (10046)
    0x273F: (7,  "0200"),  # Tầng 07 (10047)
    0x2740: (8,  "0200"),  # Tầng 08 (10048)
    0x2742: (9,  "0200"),  # Tầng 09 (10050)
    0x2743: (10, "0200"),  # Tầng 10 (10051)
    0x2741: (11, "0200"),  # Tầng 11 (10049)
    0x2744: (12, "0200"),  # Tầng 12 (10052)
    0x2746: (13, "0200"),  # Tầng 13 (10054)
    0x2747: (14, "0200"),  # Tầng 14 (10055)
    0x2748: (15, "0200"),  # Tầng 15 (10056)
    0x2778: (16, "0100"),  # Tầng 16 (10104)
    0x2779: (17, "0100"),  # Tầng 17 (10105)
    0x277A: (18, "0100"),  # Tầng 18 (10106)
    0x277B: (19, "0100"),  # Tầng 19 (10107)
    0x277C: (20, "0200"),  # Tầng 20 (10108)
    0x277D: (21, "0100"),  # Tầng 21 (10109)
    0x277E: (22, "0100"),  # Tầng 22 (10110)
    0x277F: (23, "0100"),  # Tầng 23 (10111)
    0x2780: (24, "0100"),  # Tầng 24 (10112)
    0x2781: (25, "0200"),  # Tầng 25 (10113)
    0x2782: (26, "0100"),  # Tầng 26 (10114)
    0x2783: (27, "0100"),  # Tầng 27 (10115)
    0x2784: (28, "0200"),  # Tầng 28 (10116)
    0x2785: (29, None),    # Tầng 29 (10117 - Tầng cuối)
}
TOWER_WARP_BY_FLOOR = {f: w for (_, (f, w)) in TOWER_MAP_INFO.items()}

# Tọa độ di chuyển chuẩn giống nhau trên mọi tầng Tháp 29:
# - Cổng dịch chuyển: (282, 115) hoặc (302, 115) (~4.3s-4.7s đi bộ)
# - NPC chiến đấu (ID 01 00): (502, 315) hoặc (522, 295) (~1.4s-1.8s đi bộ từ điểm spawn 345,245)
TOWER_PORTAL_WALK = (7, 282, 115)
TOWER_PORTAL_WALK_ALT = (6, 302, 115)
TOWER_NPC_WALK = (5, 502, 315)
TOWER_NPC_WALK_ALT = (5, 522, 295)


def build_walk_packet(direction: int, x: int, y: int, b5: int = 0xC5) -> bytes:
    """Đóng gói lệnh di chuyển C->S Op:0x06 Sub:0x01 [dir, x(2B LE), y(2B LE), b5, b6]."""
    b6 = random.randint(0xC8, 0xFE)
    return struct.pack("<BBBHHBB", 0x06, 0x01, direction & 0xFF, x & 0xFFFF, y & 0xFFFF, b5 & 0xFF, b6)


def get_item_name(code_int):
    code_hex = f"0x{code_int:04X}"
    if code_hex in ITEM_DB and ITEM_DB[code_hex].get("name"):
        return ITEM_DB[code_hex]["name"]
    if code_int in TOWER_TRASH_ITEMS:
        return TOWER_TRASH_ITEMS[code_int]
    return code_hex


def detect_profile_for_proc(proc_name: str, fallback_row: int = 2) -> dict:
    low = proc_name.lower()
    for key, prof in DEFAULT_PROFILES.items():
        if key in low:
            return dict(prof)
    return {
        "role": "Carry",
        "row": fallback_row,
        "p1_char": "043b",
        "p1_pet": "1f3b",
        "p2_char": "043b",
        "p2_pet": "1f3b",
        "pet_id": 0,
    }


# ==============================================================================
# HÀM MÃ HÓA & ĐÓNG GÓI GIAO THỨC WLO
# ==============================================================================
def pack_wlo_packet(body_bytes: bytes) -> bytes:
    """Đóng gói Magic Header 0xF4 0x44, uint16 LE Length và XOR 0xAD."""
    header = struct.pack("<HH", 0x44F4, len(body_bytes))
    plain = header + body_bytes
    return bytes(b ^ 0xAD for b in plain)


def unpack_wlo_stream(raw_bytes: bytes, buffer: bytearray):
    """Giải mã luồng dữ liệu mạng WLO bằng XOR 0xAD và bóc tách gói."""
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
# FRIDA JAVASCRIPT CODE (SEND/RECV HOOK + RAM BAG SCAN + PET INFO)
# ==============================================================================
FRIDA_JS = """
var activeSocket = -1;
var isInjected = false;
var cachedBagBase = null;
var hookedPtrs = {};

var ws2 = Process.getModuleByName('ws2_32.dll');
var sendPtr = ws2 ? ws2.getExportByName('send') : null;
var getpeernamePtr = ws2 ? ws2.getExportByName('getpeername') : null;
var sendFunc = sendPtr ? new NativeFunction(sendPtr, 'int', ['int', 'pointer', 'int', 'int']) : null;
var getpeernameFunc = getpeernamePtr ? new NativeFunction(getpeernamePtr, 'int', ['pointer', 'pointer', 'pointer']) : null;

function isWloPacketHeader(bufPtr, len) {
    if (len < 4) return false;
    try {
        // 0xF4 ^ 0xAD = 0x59, 0x44 ^ 0xAD = 0xE9
        return (bufPtr.readU8() === 0x59 && bufPtr.add(1).readU8() === 0xE9);
    } catch(e) {
        return false;
    }
}

function scanActiveSocket() {
    if (activeSocket > 0) return activeSocket;
    if (!getpeernameFunc) return -1;
    var sockaddr = Memory.alloc(32);
    var lenPtr = Memory.alloc(4);
    var fallbackSock = -1;
    for (var h = 4; h < 65536; h += 4) {
        lenPtr.writeU32(32);
        var ret = getpeernameFunc(ptr(h), sockaddr, lenPtr);
        if (ret === 0) {
            var port = (sockaddr.add(2).readU8() << 8) | sockaddr.add(3).readU8();
            if (port === 6414) {
                activeSocket = h;
                return h;
            }
            if (fallbackSock <= 0 && port > 1024) {
                fallbackSock = h;
            }
        }
    }
    if (fallbackSock > 0) activeSocket = fallbackSock;
    return activeSocket;
}

function hookRecv(modName) {
    try {
        var mod = Process.getModuleByName(modName);
        if (!mod) return;
        var rPtr = mod.getExportByName('recv');
        if (!rPtr) return;
        var key = 'recv:' + rPtr.toString();
        if (hookedPtrs[key]) return;
        hookedPtrs[key] = true;
        Interceptor.attach(rPtr, {
            onEnter: function(args) {
                this.buf = args[1];
                this.sock = args[0].toInt32();
            },
            onLeave: function(retval) {
                var len = retval.toInt32();
                if (len > 0) {
                    try {
                        if (this.sock > 0 && (activeSocket <= 0 || isWloPacketHeader(this.buf, len))) {
                            activeSocket = this.sock;
                        }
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
        var key = 'send:' + sPtr.toString();
        if (hookedPtrs[key]) return;
        hookedPtrs[key] = true;
        Interceptor.attach(sPtr, {
            onEnter: function(args) {
                var sock = args[0].toInt32();
                var len = args[2].toInt32();
                if (sock > 0 && (activeSocket <= 0 || isWloPacketHeader(args[1], len))) {
                    activeSocket = sock;
                }
                if (isInjected) return;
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

function readBagMemory() {
    if (cachedBagBase) {
        try {
            var items = {};
            for (var s = 1; s <= 50; s++) {
                var entry = cachedBagBase.add((s - 1) * 4);
                var slot = entry.readU8();
                var code = entry.add(1).readU16();
                var qty = entry.add(3).readU8();
                if (slot === s && code > 0 && qty > 0) items[s] = {code: code, qty: qty};
            }
            if (Object.keys(items).length > 0) return {success: true, items: items};
        } catch(e) { cachedBagBase = null; }
    }

    var ranges = Process.enumerateRanges('rw-');
    var sigs = ['32 00 00 00 00 01', '32 00 00 00 00 00 00 00 00'];
    var candidates = [];

    for (var si = 0; si < sigs.length; si++) {
        var sPattern = sigs[si];
        for (var i = 0; i < ranges.length; i++) {
            var r = ranges[i];
            if (r.size > 2 * 1024 * 1024) continue;
            try {
                var m = Memory.scanSync(r.base, r.size, sPattern);
                for (var j = 0; j < m.length; j++) {
                    var base = m[j].address.add(5);
                    var items = {};
                    var count50 = 0;
                    for (var s = 1; s <= 50; s++) {
                        var entry = base.add((s - 1) * 4);
                        var slot = entry.readU8();
                        var code = entry.add(1).readU16();
                        var qty = entry.add(3).readU8();
                        if (slot === s && code > 0 && qty > 0) {
                            items[s] = {code: code, qty: qty};
                            if (qty === 50) count50++;
                        }
                    }
                    var cnt = Object.keys(items).length;
                    if (cnt >= 2 && (count50 / cnt) < 0.70) {
                        candidates.push({base: base, count: cnt, items: items});
                    }
                }
            } catch(e) {}
        }
        if (candidates.length > 0) break;
    }

    if (candidates.length === 0) return {success: false, items: {}};
    candidates.sort(function(a, b) {
        if (b.count !== a.count) return b.count - a.count;
        return b.base.compare(a.base);
    });
    cachedBagBase = candidates[0].base;
    return {success: true, items: candidates[0].items};
}

function readPetInfo() {
    try {
        var playerPtr = ptr('0x8b76dc').readPointer().readPointer();
        if (playerPtr.isNull()) return {success: false};
        var activeSlot = playerPtr.add(0x2230).readU8();
        var pets = [];
        for (var i = 1; i <= 4; i++) {
            var pSlot = playerPtr.add(0x21e8 + i * 4).readPointer();
            if (!pSlot.isNull()) {
                var pId = pSlot.add(4).readU32();
                var pIdx = pSlot.add(0x21bc).readU8();
                var exists = pSlot.add(0xb0).readU8();
                var curHp = pSlot.add(0x158).readU32();
                var maxHp = pSlot.add(0x84).readU32();
                if (pId > 0 && exists > 0) {
                    pets.push({
                        slot: i,
                        id: pId,
                        idx: pIdx,
                        curHp: curHp,
                        maxHp: maxHp,
                        is_active: (activeSlot === i)
                    });
                }
            }
        }
        return {success: true, activeSlot: activeSlot, pets: pets};
    } catch(e) {
        return {success: false, error: e.toString()};
    }
}

rpc.exports = {
    getsocket: function() { return scanActiveSocket(); },
    sendraw: function(hex) { return doSendRaw(hex); },
    readbag: function() { return readBagMemory(); },
    readpetinfo: function() { return readPetInfo(); }
};
"""


# ==============================================================================
# NODE QUẢN LÝ TỪNG CLIENT GAME (1 ĐẾN 4 CLIENT)
# ==============================================================================
class TowerClientNode:
    def __init__(self, slot_idx: int, app):
        self.slot_idx = slot_idx
        self.app = app

        self.pid = None
        self.proc_name = ""
        self.short_name = f"Slot {slot_idx + 1}"
        self.session = None
        self.script = None
        self.active_socket = -1
        self.char_id = None

        self.c2s_buf = bytearray()
        self.s2c_buf = bytearray()
        self.last_sig = None
        self.last_sig_t = 0.0

        # Trạng thái tổ đội (Auto-Party Op 0x0D)
        self.in_party = False
        self.party_members = set()

        # Trạng thái chiến đấu của riêng client này (State Machine chuẩn WLO)
        self.in_combat = False
        self.combat_row = 2
        self.row_auto_detected = False
        self.has_pet_in_battle = True
        self.combat_turn = 0
        self.battle_phase = "IDLE"   # IDLE -> STARTING -> INPUT -> ANIMATING
        self.waiting_next_turn = False
        self.saw_anim_this_turn = False
        self.last_anim_time = 0.0
        self.saw_round_clear = False
        self.saw_battle_end_flag = False
        self.round_open_time = 0.0
        self.round_open_event = threading.Event()
        self.turn_ready_event = threading.Event()
        self.combat_ended_event = threading.Event()
        self.map_loaded_event = threading.Event()
        self.current_map_id = None
        self.current_floor_from_map = None
        self.last_walk_b5 = 0xC5
        self.last_dialog_type = None
        self.dialog_prompt_event = threading.Event()
        self.dialog_ack_event = threading.Event()
        self.dialog_closed_event = threading.Event()
        self.acked_actors = set()
        self.ack_lock = threading.Lock()
        self.alive_enemies = set()
        self.enemies_lock = threading.Lock()
        self.default_pet_id = 0

        # Widget references (gán khi build UI)
        self.combo_proc = None
        self.btn_attach = None
        self.lbl_status = None
        self.entry_char_id = None
        self.spin_row = None
        self.combo_role = None
        self.entry_p1_char = None
        self.entry_p1_pet = None
        self.entry_p2_char = None
        self.entry_p2_pet = None

    def is_connected(self) -> bool:
        return self.script is not None

    def attach(self, pid: int, proc_name: str) -> bool:
        self.detach()
        try:
            dev = frida.get_local_device()
            self.session = dev.attach(pid)
            self.script = self.session.create_script(FRIDA_JS)
            self.script.on("message", self._on_message)
            self.script.load()

            self.pid = pid
            self.proc_name = proc_name
            self.short_name = proc_name.replace(".exe", "").replace("alogin-", "").replace("alogin", "") or f"P{pid}"
            self.active_socket = self.script.exports_sync.getsocket()

            # Nạp preset phù hợp theo tên tiến trình
            prof = detect_profile_for_proc(proc_name, fallback_row=min(4, self.slot_idx + 1))
            self.combat_row = prof["row"]
            self.default_pet_id = prof["pet_id"]
            self.in_party = False
            self.party_members.clear()

            # Nhận diện Char ID đã biết từ database
            base_key = proc_name.lower().replace(".exe", "")
            short_key = self.short_name.lower()
            self.char_id = self.app.known_chars.get(base_key) or self.app.known_chars.get(short_key)
            self._apply_profile_to_ui(prof)
            self._update_char_id_ui()

            cid_str = f"0x{self.char_id:04X}" if self.char_id else "Chưa biết"
            self.app.log("SUCCESS", f"[{self.short_name}] ✔ Đã kết nối PID {pid} | Socket #{self.active_socket} | CharID: {cid_str} | Role: {prof['role']} (Row {self.combat_row})")
            return True
        except Exception as e:
            self.detach()
            self.app.log("ERROR", f"[Slot {self.slot_idx + 1}] ❌ Không thể attach {proc_name}: {e}")
            return False

    def _apply_profile_to_ui(self, prof: dict):
        if self.spin_row:
            self.spin_row.delete(0, "end")
            self.spin_row.insert(0, str(prof["row"]))
        if self.combo_role:
            self.combo_role.set(prof["role"])
        for entry, key in (
            (self.entry_p1_char, "p1_char"),
            (self.entry_p1_pet, "p1_pet"),
            (self.entry_p2_char, "p2_char"),
            (self.entry_p2_pet, "p2_pet"),
        ):
            if entry:
                entry.delete(0, "end")
                entry.insert(0, prof[key])

    def detach(self):
        if self.script:
            try:
                self.script.unload()
            except Exception:
                pass
        if self.session:
            try:
                self.session.detach()
            except Exception:
                pass
        self.script = None
        self.session = None
        self.pid = None
        self.active_socket = -1
        self.in_combat = False
        self.row_auto_detected = False
        self.battle_phase = "IDLE"
        self.current_map_id = None
        self.current_floor_from_map = None
        self.in_party = False
        self.party_members.clear()

    def _update_char_id_ui(self):
        if self.entry_char_id and self.char_id:
            val = f"0x{self.char_id:04X}"
            def _set():
                self.entry_char_id.delete(0, "end")
                self.entry_char_id.insert(0, val)
            if threading.current_thread() is threading.main_thread():
                _set()
            else:
                self.app.root.after(0, _set)

    def get_char_id(self):
        if self.entry_char_id:
            parsed = parse_char_id_text(self.entry_char_id.get())
            if parsed and parsed > 100:
                self.char_id = parsed
        return self.char_id

    def set_char_id(self, cid: int):
        if cid and 1000 < cid < 0x10000000:
            self.char_id = cid
            if self.proc_name:
                self.app.known_chars[self.proc_name.lower().replace(".exe", "")] = cid
                self.app.known_chars[self.short_name.lower()] = cid
                save_known_chars(self.app.known_chars)
            self._update_char_id_ui()

    def accept_party(self, partner_id: int) -> bool:
        """Gửi C->S Op: 0x0D Sub: 0x03 [0x01, Partner_ID (4B LE)]"""
        body = bytes([0x0D, 0x03, 0x01]) + struct.pack("<I", partner_id)
        ok = self.send_packet(body)
        self.app.log("SUCCESS", f"👥 [{self.short_name}] Đã đồng ý vào tổ đội cùng ID 0x{partner_id:08X}")
        return ok

    def request_join_or_invite(self, target_id: int) -> bool:
        """Gửi C->S Op: 0x0D Sub: 0x01 [Target_ID (4B LE)]"""
        body = bytes([0x0D, 0x01]) + struct.pack("<I", target_id)
        return self.send_packet(body)

    def leave_party(self, is_leader: bool = False) -> bool:
        """Rời nhóm (0D 02) hoặc giải tán nhóm nếu là Đội trưởng (0D 04 <CharID>)."""
        cid = self.get_char_id()
        if is_leader and cid:
            body = bytes([0x0D, 0x04]) + struct.pack("<I", cid)
        else:
            body = bytes([0x0D, 0x02])
        ok = self.send_packet(body)
        self.in_party = False
        self.party_members.clear()
        self.app.refresh_client_status(self)
        return ok

    def send_packet(self, body_bytes: bytes) -> bool:
        if not self.script:
            return False
        enc = pack_wlo_packet(body_bytes)
        try:
            res = self.script.exports_sync.sendraw(enc.hex())
            return isinstance(res, dict) and bool(res.get("success"))
        except Exception as e:
            self.app.log("ERROR", f"[{self.short_name}] Lỗi sendraw: {e}")
            return False

    def _set_row_ui(self, row: int):
        if not (1 <= row <= 4):
            return
        self.combat_row = row
        if self.spin_row:
            def _upd(r=row):
                self.spin_row.delete(0, "end")
                self.spin_row.insert(0, str(r))
            if threading.current_thread() is threading.main_thread():
                _upd()
            else:
                self.app.root.after(0, _upd)

    def get_row(self) -> int:
        # Khi đang trong trận và đã nhận diện chính xác từ gói 0B FA (Rec 0),
        # luôn ưu tiên self.combat_row để tránh đọc phải giá trị cũ trên Spinbox trước khi UI kịp cập nhật
        if self.in_combat and self.row_auto_detected and 1 <= self.combat_row <= 4:
            return self.combat_row
        if self.spin_row:
            try:
                v = int(self.spin_row.get().strip())
                if 1 <= v <= 4:
                    return v
            except Exception:
                pass
        return self.combat_row

    def get_skills_for_floor(self, floor: int, switch_floor: int):
        if floor < switch_floor:
            c = (self.entry_p1_char.get().strip().lower() if self.entry_p1_char else "75ea") or "75ea"
            p = (self.entry_p1_pet.get().strip().lower() if self.entry_p1_pet else "75ea") or "75ea"
        else:
            c = (self.entry_p2_char.get().strip().lower() if self.entry_p2_char else "043b") or "043b"
            p = (self.entry_p2_pet.get().strip().lower() if self.entry_p2_pet else "1f3b") or "1f3b"
        return c, p

    def get_role(self) -> str:
        return self.combo_role.get().strip() if self.combo_role else "Carry"

    def _on_message(self, message, data):
        if message.get("type") != "send" or not data:
            return
        payload = message.get("payload", {})
        direction = payload.get("dir", "")
        sock = payload.get("sock", -1)
        if sock > 0:
            self.active_socket = sock

        buf = self.s2c_buf if direction == "recv" else self.c2s_buf
        packets = unpack_wlo_stream(data, buf)
        now = time.time()

        for opcode, subcode, pdata, pkt_raw in packets:
            sig = (direction, opcode, subcode, pdata[:8])
            if sig == self.last_sig and (now - self.last_sig_t) < 0.05:
                continue
            self.last_sig = sig
            self.last_sig_t = now
            self._handle_packet(direction, opcode, subcode, pdata)

    def _handle_packet(self, direction: str, opcode, subcode, data: bytes):
        # Tự học hàng chiến đấu (row) hoặc byte di chuyển khi người chơi thao tác thủ công
        if direction == "send":
            if opcode == 0x32 and subcode == 0x01 and len(data) >= 2:
                if data[0] in (3, 4) and 1 <= data[1] <= 4:
                    self.row_auto_detected = True
                    self._set_row_ui(data[1])
            elif opcode == 0x06 and subcode == 0x01 and len(data) >= 6:
                self.last_walk_b5 = data[5]
            return

        if direction != "recv":
            return

        # 0. TỰ ĐỘNG HỌC CHAR ID TỪ GÓI MẠNG NẾU CHƯA BIẾT
        # (KHÔNG học từ 0B 00 vì 0B 00 có thể chứa CharID của người chơi khác trên cùng map!)
        if not self.char_id:
            if opcode == 0x05 and subcode == 0x08 and len(data) >= 4:
                self.set_char_id(struct.unpack("<I", data[:4])[0])
            elif opcode == 0x17 and subcode == 0x4D and len(data) >= 4:
                self.set_char_id(struct.unpack("<I", data[:4])[0])

        # 0.5. HỆ THỐNG TỔ ĐỘI (Op: 0x0D - Auto-Accept & Đồng bộ đội hình)
        if opcode == 0x0D:
            if subcode == 0x01 and len(data) >= 4:
                sender_id = struct.unpack("<I", data[:4])[0]
                self.app.log("PRIMARY", f"👥 [{self.short_name}] Nhận yêu cầu/lời mời tổ đội từ ID 0x{sender_id:08X}")
                self.app.learn_char_id(sender_id, exclude_node=self)
                if self.app.var_auto_accept_party.get():
                    def _do_accept(sid=sender_id):
                        time.sleep(0.05)
                        self.accept_party(sid)
                    threading.Thread(target=_do_accept, daemon=True).start()
            elif subcode == 0x03 and len(data) >= 5:
                if data[0] == 1:
                    mem_id = struct.unpack("<I", data[1:5])[0]
                    self.in_party = True
                    self.party_members.add(mem_id)
                    self.app.log("SUCCESS", f"👥 [{self.short_name}] ★ Thành viên 0x{mem_id:08X} đã gia nhập tổ đội!")
                    self.app.refresh_client_status(self)
            elif subcode == 0x05 and len(data) >= 8:
                mem_id = struct.unpack("<I", data[:4])[0]
                lead_id = struct.unpack("<I", data[4:8])[0]
                self.in_party = True
                self.party_members.update((mem_id, lead_id))
                self.app.refresh_client_status(self)
            elif subcode == 0x06 and len(data) >= 9:
                mem_id = struct.unpack("<I", data[:4])[0]
                lead_id = struct.unpack("<I", data[5:9])[0]
                self.in_party = True
                self.party_members.update((mem_id, lead_id))
                self.app.refresh_client_status(self)
            elif subcode == 0x0F:
                if len(data) >= 5 and data[0] == 0x01:
                    old_lead = struct.unpack("<I", data[1:5])[0]
                    self.app.log("PRIMARY", f"👑 [{self.short_name}] Nhận đề nghị nhường Đội trưởng từ 0x{old_lead:08X} -> Tự đồng ý!")
                    def _accept_lead():
                        time.sleep(0.05)
                        self.send_packet(bytes([0x0D, 0x0A, 0x03]))
                    threading.Thread(target=_accept_lead, daemon=True).start()
                elif len(data) >= 9 and data[0] == 0x03:
                    new_lead = struct.unpack("<I", data[1:5])[0]
                    self.app.on_leader_changed(new_lead)
            elif subcode in (0x02, 0x04):
                self.in_party = False
                self.party_members.clear()
                self.app.log("WARN", f"👥 [{self.short_name}] Đã rời / giải tán tổ đội.")
                self.app.refresh_client_status(self)
            return

        # 1. BẮT ĐẦU / KẾT THÚC TRẬN ĐÁNH (Op: 0x0B)
        if opcode == 0x0B:
            if subcode in (0xFA, 0x02):
                self._parse_initial_battle_grid(data)
                self.in_combat = True
                self.combat_turn = 0
                self.battle_phase = "STARTING"
                self.waiting_next_turn = False
                self.saw_anim_this_turn = False
                self.saw_round_clear = False
                self.saw_battle_end_flag = False
                self.round_open_event.clear()
                self.turn_ready_event.clear()
                self.combat_ended_event.clear()
                with self.ack_lock:
                    self.acked_actors.clear()
                self.app.on_client_combat_start(self)

            elif subcode == 0x01 and len(data) >= 2 and self.in_combat:
                # Quái hoặc đơn vị tử trận
                col, row = data[0], data[1]
                if col in (1, 2) and 1 <= row <= 4:
                    with self.enemies_lock:
                        self.alive_enemies.discard(f"{col:02x}{row:02x}")
                    self.app.update_enemies_display()

            elif subcode == 0x05 and len(data) >= 14 and self.in_combat:
                # Quái chi viện xuất hiện trong trận (32-byte record)
                col, row = data[12], data[13]
                if col in (1, 2) and 1 <= row <= 4:
                    with self.enemies_lock:
                        self.alive_enemies.add(f"{col:02x}{row:02x}")
                    self.app.update_enemies_display()

            elif subcode == 0x0C and self.in_combat:
                # Cờ xác nhận trận chiến của CHÍNH client này vừa thắng/kết thúc (luôn đi ngay trước 0B 00)
                self.saw_battle_end_flag = True

            elif subcode == 0x00:
                if self.in_combat:
                    end_cid = struct.unpack("<I", data[:4])[0] if len(data) >= 4 else 0
                    # Chỉ kết thúc trận nếu là CharID của chính client này (hoặc đã nhận cờ 0B 0C)
                    if self.saw_battle_end_flag or not self.char_id or end_cid == self.char_id:
                        self.in_combat = False
                        self.battle_phase = "IDLE"
                        self.waiting_next_turn = False
                        self.saw_battle_end_flag = False
                        with self.enemies_lock:
                            self.alive_enemies.clear()
                        with self.ack_lock:
                            self.acked_actors.clear()
                        self.combat_ended_event.set()
                        self.round_open_event.set()
                        self.turn_ready_event.set()
                        self.app.on_client_combat_end(self)

        # 2. HOẠT ẢNH RA CHIÊU (Op: 0x32 Sub: 0x06 / 0x01) -> TUYỆT ĐỐI KHÔNG GỬI SKILL LÚC NÀY
        elif opcode == 0x32 and subcode in (0x01, 0x06):
            if self.in_combat:
                self.battle_phase = "ANIMATING"
                self.saw_anim_this_turn = True
                self.last_anim_time = time.time()
                self.round_open_event.clear()
                self.turn_ready_event.clear()

        # 3. TÍN HIỆU MỞ LƯỢT NHẬP LỆNH CHÍNH XÁC TỪ SERVER (Op: 0x34 Sub: 0x01)
        elif opcode == 0x34 and subcode == 0x01:
            if not self.in_combat and self.app.auto_running:
                # Khôi phục trạng thái nếu người dùng bấm Bắt đầu khi đang ở giữa trận
                self.in_combat = True
                self.battle_phase = "INPUT"
                self.app.on_client_combat_start(self)
            if self.in_combat:
                self.battle_phase = "INPUT"
                self.round_open_time = time.time()
                self.round_open_event.set()
                if self.waiting_next_turn and (self.saw_anim_this_turn or self.saw_round_clear):
                    self.turn_ready_event.set()

        # 4. CẬP NHẬT LƯỢT, ACK LỆNH PHE TA & QUÁI CÒN SỐNG (Op: 0x35 Sub: 0x05 / 0x03)
        elif opcode == 0x35 and self.in_combat and len(data) == 2:
            col, row = data[0], data[1]
            if subcode == 0x05:
                if col in (3, 4) and 1 <= row <= 4:
                    # Server xác nhận (ACK) đã nhận lệnh ra chiêu của đơn vị phe ta (col=4 Char / col=3 Pet)
                    with self.ack_lock:
                        self.acked_actors.add((col, row))
                elif col in (1, 2) and 1 <= row <= 4:
                    pos_hex = f"{col:02x}{row:02x}"
                    with self.enemies_lock:
                        self.alive_enemies.add(pos_hex)
                    # Fallback mở lượt mới nếu lỡ mất gói Op:0x34 Sub:0x01 sau khi đã xóa bảng 35 03
                    if self.waiting_next_turn and self.saw_round_clear:
                        self.battle_phase = "INPUT"
                        self.round_open_event.set()
                        self.turn_ready_event.set()
                    self.app.update_enemies_display()
            elif subcode == 0x03:
                if col in (1, 2) and 1 <= row <= 4:
                    pos_hex = f"{col:02x}{row:02x}"
                    with self.enemies_lock:
                        self.alive_enemies.discard(pos_hex)
                    self.saw_round_clear = True
                    with self.ack_lock:
                        self.acked_actors.clear()
                    self.app.update_enemies_display()

        # 5. ĐÃ CHUYỂN SANG TẦNG / MAP MỚI (Op: 0x0C Warp Map & Op: 0x16 Sub: 0x04)
        elif opcode == 0x0C and subcode is not None and len(data) >= 9:
            full = bytes([subcode]) + data
            cid = struct.unpack("<I", full[0:4])[0]
            map_id = struct.unpack("<H", full[4:6])[0]
            if (map_id in TOWER_MAP_INFO or map_id == 0x2F21) and (not self.char_id or cid == self.char_id):
                self.current_map_id = map_id
                self.map_loaded_event.set()
                if map_id in TOWER_MAP_INFO:
                    f_num, _ = TOWER_MAP_INFO[map_id]
                    self.current_floor_from_map = f_num
                    self.app.on_client_map_changed(self, map_id, f_num)

        elif opcode == 0x16 and subcode == 0x04:
            self.map_loaded_event.set()

        # 5.5. HỘP THOẠI NPC & ĐÓNG THOẠI (Op: 0x14 Sub: 0x01 / 0x0A / 0x08)
        elif opcode == 0x14:
            if subcode == 0x01:
                # data[4] == 0x06 -> Hộp thoại Yes/No (chọn 14 09 1e); data[4] == 0x01 -> Thoại chữ (bấm 14 06)
                self.last_dialog_type = data[4] if len(data) >= 5 else 0x01
                self.dialog_prompt_event.set()
            elif subcode == 0x0A:
                self.dialog_ack_event.set()
            elif subcode == 0x08:
                self.dialog_closed_event.set()

        # 6. NHẬN PHẦN THƯỞNG (Op: 0x17 Sub: 0x06)
        elif opcode == 0x17 and subcode == 0x06 and len(data) >= 3:
            code = struct.unpack("<H", data[0:2])[0]
            qty = data[2] if len(data) == 31 else (struct.unpack("<H", data[2:4])[0] if len(data) >= 4 else data[2])
            if code > 0 and qty > 0:
                self.app.on_client_reward(self, code, qty)

    def _parse_initial_battle_grid(self, data: bytes):
        """
        Bóc tách các 32-byte record trong S->C Op:0x0B Sub:0xFA:
        - Rec 0 (data[2:34]) LUÔN LUÔN là nhân vật của chính client nhận gói:
          * rec0[2:6] (uint32 LE) = CharID của chính client này
          * rec0[12] = Col (04 = Char), rec0[13] = Hàng chiến đấu thật (Row 1..4)
        - Các bản ghi còn lại chứa đồng đội, Pet (col=3, row=own_row) và toàn bộ quái (col=1/2).
        """
        enemies = set()
        pet_rows = set()
        own_row = None
        own_cid = None

        if len(data) >= 34:
            rec0 = data[2:34]
            cid0 = struct.unpack("<I", rec0[2:6])[0]
            col0, row0 = rec0[12], rec0[13]
            if col0 in (3, 4) and 1 <= row0 <= 4:
                own_row = row0
                if 1000 < cid0 < 0x10000000:
                    own_cid = cid0

        off = 2
        while off + 32 <= len(data):
            rec = data[off:off + 32]
            col, row = rec[12], rec[13]
            if col in (1, 2) and 1 <= row <= 4:
                enemies.add(f"{col:02x}{row:02x}")
            elif col == 3 and 1 <= row <= 4:
                pet_rows.add(row)
            off += 32

        with self.enemies_lock:
            self.alive_enemies = enemies

        if own_cid and self.char_id != own_cid:
            self.set_char_id(own_cid)

        if own_row is not None:
            self.row_auto_detected = True
            self._set_row_ui(own_row)
            self.has_pet_in_battle = (own_row in pet_rows) if len(data) >= 66 else True
            pet_str = "Có Pet" if self.has_pet_in_battle else "Không Pet"
            self.app.log("INFO", f"🎯 [{self.short_name}] Nhận diện đội hình: Row {own_row} ({pet_str}) | Quái: {len(enemies)}")
        else:
            self.has_pet_in_battle = True


# ==============================================================================
# GIAO DIỆN ĐỒ HỌA CHÍNH: WLO AUTO SKY TOWER 29
# ==============================================================================
class WLOTower29AutoApp:
    def __init__(self, root):
        self.root = root
        self.root.title("WLO AUTO THÁP 29 TẦNG (SKY TOWER) - LIVE FRIDA CONTROLLER")
        self.root.geometry("1180x900")
        self.root.minsize(1060, 780)
        self.root.configure(bg=THEME["bg_dark"])

        self.known_chars = load_known_chars()
        self.leader_slot_var = tk.IntVar(value=0)
        self.clients = [TowerClientNode(i, self) for i in range(4)]
        self.available_procs = []

        # Trạng thái leo tháp
        self.auto_running = False
        self.stop_requested = False
        self.current_floor = 1
        self.floors_cleared = 0
        self.start_time = None
        self.in_floor_battle = False
        self.floor_battle_started = threading.Event()
        self.floor_battle_ended = threading.Event()
        self.auto_thread = None
        self.state_lock = threading.Lock()

        # Kho thống kê phần thưởng & rác đã vứt
        self.accumulated_rewards = {}
        self.total_trash_discarded = 0
        self.total_pets_resummoned = 0

        self._setup_styles()
        self._build_ui()
        self.root.after(300, self.action_refresh_processes)

    # --------------------------------------------------------------------------
    # UI STYLES & LAYOUT
    # --------------------------------------------------------------------------
    def _setup_styles(self):
        self.style = ttk.Style()
        self.style.theme_use("clam")
        self.style.configure(".", background=THEME["bg_main"], foreground=THEME["text_main"], font=FONT_BODY)
        self.style.configure("TFrame", background=THEME["bg_main"])
        self.style.configure("TLabelframe", background=THEME["bg_card"], foreground=THEME["primary"], relief="groove")
        self.style.configure("TLabelframe.Label", background=THEME["bg_card"], foreground=THEME["primary"], font=FONT_HEADER)
        self.style.configure("TCombobox", fieldbackground=THEME["bg_sub"], background=THEME["bg_card"], foreground=THEME["text_main"])
        self.style.configure("Treeview", background=THEME["bg_dark"], fieldbackground=THEME["bg_dark"], foreground=THEME["text_main"], rowheight=22)
        self.style.configure("Treeview.Heading", background=THEME["bg_sub"], foreground=THEME["primary"], font=FONT_BODY_BOLD)

    def _build_ui(self):
        # 1. HEADER BAR
        header = tk.Frame(self.root, bg=THEME["bg_dark"], pady=8, padx=12)
        header.pack(fill="x", side="top")

        tk.Label(
            header,
            text="🏰 WLO AUTO THÁP 29 TẦNG (SKY TOWER) - LIVE FRIDA CONTROLLER",
            font=FONT_TITLE,
            fg=THEME["primary"],
            bg=THEME["bg_dark"],
        ).pack(side="left")

        tk.Label(
            header,
            text="Hỗ trợ 1–4 Client | Auto-Party 0x0D | Chiến thuật Hàng 2 & 3 | Dọn Rác + Xuất Pet",
            font=FONT_BODY,
            fg=THEME["text_muted"],
            bg=THEME["bg_dark"],
        ).pack(side="right", padx=5)

        # 2. KHUNG KẾT NỐI 1-4 CLIENT & CẤU HÌNH CHIÊU THỨC THEO GIAI ĐOẠN
        clients_box = tk.LabelFrame(
            self.root,
            text="  🖥️ KẾT NỐI CLIENT & CHIÊU THỨC (1–4 TÀI KHOẢN)  ",
            bg=THEME["bg_card"],
            fg=THEME["primary"],
            font=FONT_HEADER,
            padx=8,
            pady=6,
        )
        clients_box.pack(fill="x", padx=12, pady=(4, 4))

        # Thanh nút chung phía trên bảng client
        top_bar = tk.Frame(clients_box, bg=THEME["bg_card"])
        top_bar.pack(fill="x", pady=(0, 6))

        tk.Button(
            top_bar, text="🔄 Quét Cửa Sổ Game", bg=THEME["bg_sub"], fg=THEME["text_main"],
            relief="flat", padx=10, pady=3, command=self.action_refresh_processes,
        ).pack(side="left", padx=(0, 6))

        tk.Button(
            top_bar, text="⚡ Kết Nối Nhanh Tất Cả (Auto Attach)", bg=THEME["primary"], fg=THEME["bg_dark"],
            font=FONT_BODY_BOLD, relief="flat", padx=12, pady=3, command=self.action_attach_all,
        ).pack(side="left", padx=(0, 6))

        tk.Button(
            top_bar, text="🔌 Ngắt Tất Cả", bg=THEME["bg_sub"], fg=THEME["red"],
            relief="flat", padx=10, pady=3, command=self.action_detach_all,
        ).pack(side="left")

        self.lbl_enemies = tk.Label(
            top_bar, text="Quái còn sống: --", bg=THEME["bg_card"], fg=THEME["cyan"], font=FONT_MONO,
        )
        self.lbl_enemies.pack(side="right", padx=6)

        # Bảng 4 slot client
        grid = tk.Frame(clients_box, bg=THEME["bg_card"])
        grid.pack(fill="x")

        headers = ["👑", "Slot", "Tiến trình (alogin*.exe)", "Kết nối", "Trạng thái", "Char ID", "Hàng", "Vai trò", "T1-21 Char(04)", "T1-21 Pet(03)", "T22+ Char(04)", "T22+ Pet(03)"]
        for c_idx, h_text in enumerate(headers):
            tk.Label(grid, text=h_text, bg=THEME["bg_card"], fg=THEME["text_muted"], font=FONT_MONO_SMALL).grid(
                row=0, column=c_idx, padx=3, pady=(0, 3), sticky="w" if c_idx == 2 else ""
            )

        for i, node in enumerate(self.clients):
            r = i + 1
            rb = tk.Radiobutton(
                grid, variable=self.leader_slot_var, value=i,
                bg=THEME["bg_card"], selectcolor=THEME["bg_dark"],
                activebackground=THEME["bg_card"],
            )
            rb.grid(row=r, column=0, padx=2, pady=2)

            tk.Label(grid, text=f"#{r}", bg=THEME["bg_card"], fg=THEME["gold"], font=FONT_BODY_BOLD).grid(row=r, column=1, padx=2, pady=2)

            cb = ttk.Combobox(grid, state="readonly", width=22, font=FONT_MONO_SMALL)
            cb.grid(row=r, column=2, padx=3, pady=2, sticky="w")
            node.combo_proc = cb

            btn = tk.Button(
                grid, text="Attach", bg=THEME["bg_sub"], fg=THEME["primary"], font=FONT_BODY_BOLD,
                relief="flat", width=7, command=lambda idx=i: self.action_toggle_slot(idx),
            )
            btn.grid(row=r, column=3, padx=3, pady=2)
            node.btn_attach = btn

            lbl_st = tk.Label(grid, text="● Off", bg=THEME["bg_card"], fg=THEME["text_muted"], font=FONT_MONO_SMALL, width=13, anchor="w")
            lbl_st.grid(row=r, column=4, padx=3, pady=2)
            node.lbl_status = lbl_st

            ent_cid = tk.Entry(grid, width=9, bg=THEME["bg_sub"], fg=THEME["purple"], font=FONT_MONO_SMALL, insertbackground=THEME["text_main"])
            ent_cid.grid(row=r, column=5, padx=3, pady=2)
            node.entry_char_id = ent_cid

            sp_row = tk.Spinbox(grid, from_=1, to=4, width=3, bg=THEME["bg_sub"], fg=THEME["cyan"], font=FONT_MONO_SMALL)
            sp_row.delete(0, "end")
            sp_row.insert(0, str(r))
            sp_row.grid(row=r, column=6, padx=3, pady=2)
            node.spin_row = sp_row

            cb_role = ttk.Combobox(grid, state="readonly", width=6, font=FONT_MONO_SMALL, values=["Carry", "Sub"])
            cb_role.set("Carry" if i == 0 else "Sub")
            cb_role.grid(row=r, column=7, padx=3, pady=2)
            node.combo_role = cb_role

            for col_off, default_hex, attr in (
                (8, "c53a" if i == 0 else ("043b" if i == 1 else "75ea"), "entry_p1_char"),
                (9, "1f3b" if i in (0, 1) else "75ea", "entry_p1_pet"),
                (10, "c53a" if i == 0 else ("043b" if i == 1 else "092f"), "entry_p2_char"),
                (11, "1f3b" if i in (0, 1) else "fb2a", "entry_p2_pet"),
            ):
                ent = tk.Entry(grid, width=6, bg=THEME["bg_sub"], fg=THEME["gold"], font=FONT_MONO_SMALL, insertbackground=THEME["text_main"])
                ent.insert(0, default_hex)
                ent.grid(row=r, column=col_off, padx=3, pady=2)
                setattr(node, attr, ent)

        # 3. LƯỚI TIẾN ĐỘ 29 TẦNG THÁP (3 HÀNG x 10 Ô)
        floors_box = tk.LabelFrame(
            self.root,
            text="  🗺️ TIẾN ĐỘ 29 TẦNG THÁP (T01 → T29)  ",
            bg=THEME["bg_card"],
            fg=THEME["primary"],
            font=FONT_HEADER,
            padx=8,
            pady=6,
        )
        floors_box.pack(fill="x", padx=12, pady=4)

        self.floor_badges = {}
        for f_num in range(1, TOTAL_FLOORS + 1):
            r_idx = (f_num - 1) // 10
            c_idx = (f_num - 1) % 10
            floors_box.columnconfigure(c_idx, weight=1)
            tag_txt = f"T{f_num:02d}"
            if f_num in (5, 6, 7, 8):
                tag_txt += " 🗑"
            elif f_num == 22:
                tag_txt += " 🔥"
            elif f_num == 29:
                tag_txt += " 👑"

            lbl = tk.Label(
                floors_box,
                text=tag_txt,
                bg=THEME["bg_sub"],
                fg=THEME["text_muted"],
                font=FONT_MONO_SMALL,
                relief="ridge",
                bd=1,
                pady=3,
            )
            lbl.grid(row=r_idx, column=c_idx, sticky="nsew", padx=2, pady=2)
            self.floor_badges[f_num] = lbl

        # 4. KHUNG CẤU HÌNH THÁP & THỐNG KÊ PHẦN THƯỞNG (2 CỘT)
        mid = tk.Frame(self.root, bg=THEME["bg_dark"])
        mid.pack(fill="x", padx=12, pady=4)
        mid.columnconfigure(0, weight=5)
        mid.columnconfigure(1, weight=5)

        # CỘT TRÁI: CẤU HÌNH LEO THÁP
        cfg_box = tk.LabelFrame(
            mid,
            text="  ⚙️ CẤU HÌNH CHIẾN THUẬT & TIỆN ÍCH THÁP 29  ",
            bg=THEME["bg_card"],
            fg=THEME["primary"],
            font=FONT_HEADER,
            padx=10,
            pady=6,
        )
        cfg_box.grid(row=0, column=0, sticky="nsew", padx=(0, 4))

        row_f = tk.Frame(cfg_box, bg=THEME["bg_card"])
        row_f.pack(fill="x", pady=2)
        tk.Label(row_f, text="Tầng bắt đầu:", bg=THEME["bg_card"], fg=THEME["text_main"]).pack(side="left")
        self.spin_start_floor = tk.Spinbox(row_f, from_=1, to=29, width=4, bg=THEME["bg_sub"], fg=THEME["cyan"], font=FONT_BODY_BOLD)
        self.spin_start_floor.delete(0, "end")
        self.spin_start_floor.insert(0, "1")
        self.spin_start_floor.pack(side="left", padx=(4, 10))

        tk.Label(row_f, text="Dừng tại tầng:", bg=THEME["bg_card"], fg=THEME["text_main"]).pack(side="left")
        self.spin_end_floor = tk.Spinbox(row_f, from_=1, to=29, width=4, bg=THEME["bg_sub"], fg=THEME["gold"], font=FONT_BODY_BOLD)
        self.spin_end_floor.delete(0, "end")
        self.spin_end_floor.insert(0, "29")
        self.spin_end_floor.pack(side="left", padx=(4, 10))

        tk.Label(row_f, text="Tổng lực từ tầng:", bg=THEME["bg_card"], fg=THEME["text_main"]).pack(side="left")
        self.spin_allout_floor = tk.Spinbox(row_f, from_=1, to=30, width=4, bg=THEME["bg_sub"], fg=THEME["orange"], font=FONT_BODY_BOLD)
        self.spin_allout_floor.delete(0, "end")
        self.spin_allout_floor.insert(0, "22")
        self.spin_allout_floor.pack(side="left", padx=4)

        # Các tùy chọn tự động (Bật / Tắt độc lập)
        party_row = tk.Frame(cfg_box, bg=THEME["bg_card"])
        party_row.pack(fill="x", pady=1)
        self.var_auto_accept_party = tk.BooleanVar(value=True)
        tk.Checkbutton(
            party_row,
            text="👥 Auto-Accept tổ đội (0x0D)",
            variable=self.var_auto_accept_party,
            bg=THEME["bg_card"], fg=THEME["text_main"], selectcolor=THEME["bg_dark"],
            activebackground=THEME["bg_card"], activeforeground=THEME["primary"],
        ).pack(side="left")

        self.var_auto_party_on_start = tk.BooleanVar(value=True)
        tk.Checkbutton(
            party_row,
            text="Tự lập đội khi Bắt đầu (≥2 acc)",
            variable=self.var_auto_party_on_start,
            bg=THEME["bg_card"], fg=THEME["cyan"], selectcolor=THEME["bg_dark"],
            activebackground=THEME["bg_card"], activeforeground=THEME["primary"],
        ).pack(side="left", padx=(10, 0))

        discard_row = tk.Frame(cfg_box, bg=THEME["bg_card"])
        discard_row.pack(fill="x", pady=2)
        self.var_auto_discard = tk.BooleanVar(value=True)
        tk.Checkbutton(
            discard_row,
            text="🗑️ Bật chế độ tự động vứt rác Tháp sau trận (0x7D48–0x7D4B)",
            variable=self.var_auto_discard,
            command=self._on_toggle_discard_mode,
            bg=THEME["bg_card"], fg=THEME["text_main"], selectcolor=THEME["bg_dark"],
            activebackground=THEME["bg_card"], activeforeground=THEME["primary"],
        ).pack(side="left")
        self.lbl_discard_state = tk.Label(
            discard_row, text="[BẬT]", bg=THEME["bg_card"], fg=THEME["green"], font=FONT_MONO_SMALL
        )
        self.lbl_discard_state.pack(side="left", padx=6)

        self.var_auto_resummon = tk.BooleanVar(value=True)
        tk.Checkbutton(
            cfg_box,
            text="🐾 Tự động xuất chiến lại Pet nếu hết máu/thu hồi (Op 0x13)",
            variable=self.var_auto_resummon,
            bg=THEME["bg_card"], fg=THEME["text_main"], selectcolor=THEME["bg_dark"],
            activebackground=THEME["bg_card"], activeforeground=THEME["primary"],
        ).pack(anchor="w", pady=2)

        climb_row = tk.Frame(cfg_box, bg=THEME["bg_card"])
        climb_row.pack(fill="x", pady=2)
        self.var_auto_dialog = tk.BooleanVar(value=True)
        tk.Checkbutton(
            climb_row,
            text="🧭 Tự động đi qua cổng chuyển tầng → đi tới NPC & đối thoại đánh tiếp",
            variable=self.var_auto_dialog,
            command=self._on_toggle_climb_mode,
            bg=THEME["bg_card"], fg=THEME["text_main"], selectcolor=THEME["bg_dark"],
            activebackground=THEME["bg_card"], activeforeground=THEME["primary"],
        ).pack(side="left")
        self.lbl_climb_state = tk.Label(
            climb_row, text="[BẬT]", bg=THEME["bg_card"], fg=THEME["green"], font=FONT_MONO_SMALL
        )
        self.lbl_climb_state.pack(side="left", padx=6)

        # CỘT PHẢI: THỐNG KÊ & KHO PHẦN THƯỞNG
        stats_box = tk.LabelFrame(
            mid,
            text="  🎁 THỐNG KÊ LEO THÁP & PHẦN THƯỞNG  ",
            bg=THEME["bg_card"],
            fg=THEME["primary"],
            font=FONT_HEADER,
            padx=8,
            pady=6,
        )
        stats_box.grid(row=0, column=1, sticky="nsew", padx=(4, 0))

        top_stat = tk.Frame(stats_box, bg=THEME["bg_card"])
        top_stat.pack(fill="x", pady=(0, 4))
        self.lbl_stat_floor = tk.Label(top_stat, text="Tầng hiện tại: Chưa chạy", bg=THEME["bg_card"], fg=THEME["gold"], font=FONT_BODY_BOLD)
        self.lbl_stat_floor.pack(side="left")
        self.lbl_stat_clean = tk.Label(top_stat, text="Rác đã vứt: 0 | Xuất Pet: 0", bg=THEME["bg_card"], fg=THEME["green"], font=FONT_MONO_SMALL)
        self.lbl_stat_clean.pack(side="right")

        cols = ("name", "code", "qty")
        self.tree_rewards = ttk.Treeview(stats_box, columns=cols, show="headings", height=5)
        self.tree_rewards.heading("name", text="Vật phẩm nhận được", anchor="w")
        self.tree_rewards.heading("code", text="Mã Hex", anchor="center")
        self.tree_rewards.heading("qty", text="SL", anchor="center")
        self.tree_rewards.column("name", width=230, anchor="w")
        self.tree_rewards.column("code", width=75, anchor="center")
        self.tree_rewards.column("qty", width=55, anchor="center")
        self.tree_rewards.pack(fill="both", expand=True)

        # 5. THANH ĐIỀU KHIỂN CHÍNH
        ctl_bar = tk.Frame(self.root, bg=THEME["bg_dark"], pady=4)
        ctl_bar.pack(fill="x", padx=12, pady=3)

        self.btn_start = tk.Button(
            ctl_bar,
            text="▶  BẮT ĐẦU AUTO THÁP 29",
            bg=THEME["green"],
            fg=THEME["bg_dark"],
            font=(FONT_FAMILY, 11, "bold"),
            relief="flat",
            padx=16,
            pady=6,
            command=self.action_start_auto,
        )
        self.btn_start.pack(side="left", padx=4)

        self.btn_stop = tk.Button(
            ctl_bar,
            text="⏹  DỪNG LẠI (STOP)",
            bg=THEME["red"],
            fg=THEME["bg_dark"],
            font=(FONT_FAMILY, 11, "bold"),
            relief="flat",
            padx=14,
            pady=6,
            state="disabled",
            command=self.action_stop_auto,
        )
        self.btn_stop.pack(side="left", padx=4)

        tk.Button(
            ctl_bar, text="👥 Lập Tổ Đội", bg=THEME["primary"], fg=THEME["bg_dark"],
            font=FONT_BODY_BOLD, relief="flat", padx=10, pady=6, command=self.action_auto_party_now,
        ).pack(side="left", padx=4)

        tk.Button(
            ctl_bar, text="🚪 Rời Đội", bg=THEME["bg_sub"], fg=THEME["yellow"],
            font=FONT_BODY_BOLD, relief="flat", padx=8, pady=6, command=self.action_leave_party_all,
        ).pack(side="left", padx=4)

        tk.Button(
            ctl_bar, text="🗑️ Dọn Rác Ngay", bg=THEME["bg_sub"], fg=THEME["orange"],
            font=FONT_BODY_BOLD, relief="flat", padx=10, pady=6, command=self.action_discard_trash_now,
        ).pack(side="left", padx=4)

        tk.Button(
            ctl_bar, text="🐾 Xuất Lại Pet", bg=THEME["bg_sub"], fg=THEME["cyan"],
            font=FONT_BODY_BOLD, relief="flat", padx=10, pady=6, command=self.action_resummon_pets_now,
        ).pack(side="left", padx=4)

        tk.Button(
            ctl_bar, text="🧭 Chuyển Tầng", bg=THEME["bg_sub"], fg=THEME["purple"],
            font=FONT_BODY_BOLD, relief="flat", padx=9, pady=6, command=self.action_advance_floor_now,
        ).pack(side="left", padx=4)

        tk.Button(
            ctl_bar, text="🎒 Quét Túi", bg=THEME["bg_sub"], fg=THEME["text_main"],
            font=FONT_BODY, relief="flat", padx=8, pady=6, command=self.action_scan_bags_now,
        ).pack(side="left", padx=4)

        tk.Button(
            ctl_bar, text="🧹 Xóa Log", bg=THEME["bg_sub"], fg=THEME["text_muted"],
            font=FONT_BODY, relief="flat", padx=8, pady=6, command=self.action_clear_log,
        ).pack(side="right", padx=4)

        # 6. NHẬT KÝ THỜI GIAN THỰC
        log_box = tk.LabelFrame(
            self.root,
            text="  📜 NHẬT KÝ HOẠT ĐỘNG THỜI GIAN THỰC  ",
            bg=THEME["bg_card"],
            fg=THEME["primary"],
            font=FONT_HEADER,
            padx=8,
            pady=6,
        )
        log_box.pack(fill="both", expand=True, padx=12, pady=(2, 10))

        self.txt_log = scrolledtext.ScrolledText(
            log_box,
            bg=THEME["bg_dark"],
            fg=THEME["text_main"],
            font=FONT_MONO,
            insertbackground=THEME["text_main"],
            relief="flat",
            height=11,
        )
        self.txt_log.pack(fill="both", expand=True)

        for tag, color in (
            ("TIME", THEME["text_muted"]),
            ("INFO", THEME["text_main"]),
            ("PRIMARY", THEME["primary"]),
            ("SUCCESS", THEME["green"]),
            ("WARN", THEME["yellow"]),
            ("ERROR", THEME["red"]),
            ("COMBAT", THEME["orange"]),
            ("STAGE", THEME["purple"]),
            ("REWARD", THEME["magenta"]),
            ("CLEAN", THEME["cyan"]),
        ):
            self.txt_log.tag_config(tag, foreground=color)

        self.log("INFO", "Chào mừng đến với WLO Auto Tháp 29 Tầng (Live Frida Controller)!")
        self.log("INFO", "Bước 1: Bấm [Kết Nối Nhanh Tất Cả] (hoặc Attach từng acc) -> Bước 2: Bấm [BẮT ĐẦU AUTO THÁP 29].")

    # --------------------------------------------------------------------------
    # LOGGING & PROCESS MANAGEMENT
    # --------------------------------------------------------------------------
    def log(self, tag: str, message: str):
        def _append():
            ts = datetime.now().strftime("%H:%M:%S")
            self.txt_log.insert("end", f"[{ts}] ", "TIME")
            t = tag.upper()
            if t not in ("TIME", "INFO", "PRIMARY", "SUCCESS", "WARN", "ERROR", "COMBAT", "STAGE", "REWARD", "CLEAN"):
                t = "INFO"
            self.txt_log.insert("end", f"{message}\n", t)
            self.txt_log.see("end")

        if threading.current_thread() is threading.main_thread():
            _append()
        else:
            self.root.after(0, _append)

    def action_clear_log(self):
        self.txt_log.delete("1.0", "end")

    def action_refresh_processes(self):
        if not frida:
            self.log("ERROR", "Thư viện 'frida' chưa được cài đặt (pip install frida).")
            return
        try:
            dev = frida.get_local_device()
            procs = [p for p in dev.enumerate_processes() if "alogin" in p.name.lower()]
            # Sắp xếp ưu tiên F02 (Đội trưởng), F04, W03, W04, Wi01
            def _order(p):
                n = p.name.lower()
                if "f02" in n: return 0
                if "f04" in n: return 1
                if "w03" in n: return 2
                if "w04" in n: return 3
                if "wi01" in n: return 4
                return 9
            procs.sort(key=_order)
            self.available_procs = procs
            values = [""] + [f"{p.name} (PID: {p.pid})" for p in procs]

            for i, node in enumerate(self.clients):
                node.combo_proc["values"] = values
                if not node.is_connected():
                    if i < len(procs):
                        node.combo_proc.set(f"{procs[i].name} (PID: {procs[i].pid})")
                    else:
                        node.combo_proc.set("")

            if procs:
                self.log("SUCCESS", f"Đã quét thấy {len(procs)} tiến trình alogin-*.exe đang mở.")
            else:
                self.log("WARN", "Chưa tìm thấy tiến trình alogin-*.exe nào.")
        except Exception as e:
            self.log("ERROR", f"Lỗi quét tiến trình: {e}")

    def action_toggle_slot(self, idx: int):
        node = self.clients[idx]
        if node.is_connected():
            name = node.short_name
            node.detach()
            node.btn_attach.config(text="Attach", fg=THEME["primary"])
            node.lbl_status.config(text="● Off", fg=THEME["text_muted"])
            self.log("WARN", f"[{name}] Đã ngắt kết nối.")
            return

        sel = node.combo_proc.get().strip()
        if not sel:
            messagebox.showwarning("Chưa chọn", f"Vui lòng chọn tiến trình cho Slot #{idx + 1}!")
            return
        pid = int(sel.split("PID:")[1].replace(")", "").strip())
        pname = sel.split("(PID:")[0].strip()

        if node.attach(pid, pname):
            node.btn_attach.config(text="Detach", fg=THEME["red"])
            self.refresh_client_status(node)
            low = pname.lower()
            if "f02" in low:
                self.leader_slot_var.set(idx)
            elif "w04" in low and not any("f02" in c.proc_name.lower() for c in self.get_connected_clients()):
                self.leader_slot_var.set(idx)

    def action_attach_all(self):
        self.action_refresh_processes()
        attached = 0
        f02_idx = None
        w04_idx = None
        for i, node in enumerate(self.clients):
            if node.is_connected():
                attached += 1
                if "f02" in node.proc_name.lower():
                    f02_idx = i
                elif "w04" in node.proc_name.lower():
                    w04_idx = i
                continue
            sel = node.combo_proc.get().strip()
            if sel:
                pid = int(sel.split("PID:")[1].replace(")", "").strip())
                pname = sel.split("(PID:")[0].strip()
                if node.attach(pid, pname):
                    node.btn_attach.config(text="Detach", fg=THEME["red"])
                    self.refresh_client_status(node)
                    if "f02" in pname.lower():
                        f02_idx = i
                    elif "w04" in pname.lower():
                        w04_idx = i
                    attached += 1
        if f02_idx is not None:
            self.leader_slot_var.set(f02_idx)
        elif w04_idx is not None:
            self.leader_slot_var.set(w04_idx)
        self.log("PRIMARY", f"Đã kết nối tổng cộng {attached} client sẵn sàng leo Tháp 29!")

    def refresh_client_status(self, node: TowerClientNode):
        def _upd():
            if not node.is_connected():
                node.lbl_status.config(text="● Off", fg=THEME["text_muted"])
                return
            sock_str = f"#{node.active_socket}" if node.active_socket > 0 else "Wait"
            party_tag = " 👥" if node.in_party else ""
            fg = THEME["green"] if node.in_party else (THEME["cyan"] if node.active_socket > 0 else THEME["yellow"])
            node.lbl_status.config(text=f"● {sock_str}{party_tag}", fg=fg)
        self.root.after(0, _upd)

    def get_leader_node(self):
        idx = self.leader_slot_var.get()
        if 0 <= idx < len(self.clients) and self.clients[idx].is_connected():
            return self.clients[idx]
        conn = self.get_connected_clients()
        return conn[0] if conn else None

    def learn_char_id(self, char_id: int, exclude_node=None):
        if not char_id or char_id <= 1000:
            return
        # Nếu chỉ còn đúng 1 client kết nối chưa có Char ID, tự gán luôn cho nó
        unknown = [c for c in self.get_connected_clients() if c is not exclude_node and not c.get_char_id()]
        if len(unknown) == 1:
            unknown[0].set_char_id(char_id)
            self.log("INFO", f"🔎 Tự động nhận diện Char ID của [{unknown[0].short_name}] = 0x{char_id:08X}")

    def on_leader_changed(self, new_leader_id: int):
        for i, c in enumerate(self.clients):
            if c.is_connected() and c.get_char_id() == new_leader_id:
                self.root.after(0, lambda idx=i: self.leader_slot_var.set(idx))
                self.log("SUCCESS", f"👑 Đã cập nhật Đội trưởng mới: [{c.short_name}] (0x{new_leader_id:08X})")
                break

    def _ensure_party_formed(self, max_rounds: int = 3) -> bool:
        connected = self.get_connected_clients()
        if len(connected) < 2:
            return True

        leader = self.get_leader_node()
        if not leader:
            return False

        lead_id = leader.get_char_id()
        if not lead_id:
            self.log("ERROR", f"❌ Đội trưởng [{leader.short_name}] chưa có Char ID! Hãy nhập Char ID (VD: 0x2EE4) vào cột Char ID.")
            return False

        members = [c for c in connected if c is not leader]
        self.log("PRIMARY", f"👥 [AUTO-PARTY] Đang lập tổ đội -> Đội trưởng [{leader.short_name}] (0x{lead_id:08X}) với {len(members)} thành viên...")

        for rnd in range(1, max_rounds + 1):
            missing = [m for m in members if not m.in_party]
            if not missing:
                leader.in_party = True
                self.refresh_client_status(leader)
                self.log("SUCCESS", f"👥 [AUTO-PARTY] ★ Toàn bộ {len(connected)} tài khoản đã vào đủ tổ đội!")
                return True

            # Bước 1: Thành viên chưa vào nhóm gửi 0D 01 tới Leader (Leader Auto-Accept 0D 03 01)
            for m in missing:
                self.log("INFO", f"   👉 [{m.short_name}] gửi xin vào nhóm [{leader.short_name}] (0x{lead_id:08X})...")
                m.request_join_or_invite(lead_id)
                time.sleep(0.15)
            time.sleep(1.2)

            # Bước 2: Fallback nếu còn thành viên chưa vào -> Leader chủ động gửi 0D 01 tới thành viên (nếu biết Char ID)
            still_missing = [m for m in members if not m.in_party]
            if still_missing:
                for m in still_missing:
                    mid = m.get_char_id()
                    if mid:
                        self.log("INFO", f"   👑 [{leader.short_name}] gửi lời mời tổ đội tới [{m.short_name}] (0x{mid:08X})...")
                        leader.request_join_or_invite(mid)
                        time.sleep(0.15)
                time.sleep(1.2)

        in_cnt = 1 + sum(1 for m in members if m.in_party)
        if in_cnt == len(connected):
            leader.in_party = True
            self.refresh_client_status(leader)
            self.log("SUCCESS", f"👥 [AUTO-PARTY] ★ Hoàn tất lập tổ đội đủ {in_cnt}/{len(connected)} tài khoản!")
            return True
        self.log("WARN", f"👥 [AUTO-PARTY] Đã đồng bộ {in_cnt}/{len(connected)} tài khoản (vẫn tiếp tục lắng nghe Auto-Accept).")
        return False

    def action_auto_party_now(self):
        connected = self.get_connected_clients()
        if len(connected) < 2:
            messagebox.showinfo("Tổ đội", "Cần kết nối ít nhất 2 cửa sổ game để lập tổ đội!")
            return
        threading.Thread(target=self._ensure_party_formed, daemon=True).start()

    def action_leave_party_all(self):
        connected = self.get_connected_clients()
        if not connected:
            return
        leader = self.get_leader_node()
        for c in connected:
            c.leave_party(is_leader=(c is leader))
        self.log("WARN", "🚪 Đã gửi lệnh rời / giải tán tổ đội cho toàn bộ client.")

    def action_detach_all(self):
        for node in self.clients:
            if node.is_connected():
                node.detach()
                node.btn_attach.config(text="Attach", fg=THEME["primary"])
                node.lbl_status.config(text="● Off", fg=THEME["text_muted"])
        self.log("WARN", "Đã ngắt kết nối toàn bộ client.")

    def get_connected_clients(self):
        return [c for c in self.clients if c.is_connected()]

    # --------------------------------------------------------------------------
    # SỰ KIỆN TỪ CÁC CLIENT NODE
    # --------------------------------------------------------------------------
    def on_client_combat_start(self, node: TowerClientNode):
        with self.state_lock:
            if not self.in_floor_battle:
                self.in_floor_battle = True
                self.floor_battle_ended.clear()
                self.floor_battle_started.set()
                self.log("COMBAT", f"⚡ [TẦNG {self.current_floor:02d}] Bắt đầu giao tranh! (Tín hiệu từ {node.short_name})")
        self.update_enemies_display()

    def on_client_combat_end(self, node: TowerClientNode):
        connected = self.get_connected_clients()
        with self.state_lock:
            if self.in_floor_battle and not any(c.in_combat for c in connected):
                self.in_floor_battle = False
                self.floor_battle_started.clear()
                self.floor_battle_ended.set()
                self.log("SUCCESS", f"🏁 [TẦNG {self.current_floor:02d}] Chiến thắng hoàn tất!")
        self.update_enemies_display()

    def on_client_map_changed(self, node: TowerClientNode, map_id: int, floor_num: int):
        leader = self.get_leader_node()
        if leader is None or node is leader:
            self.log("STAGE", f"🗺️ [{node.short_name}] Đã nạp bản đồ Tầng {floor_num:02d} (Map 0x{map_id:04X})")

    def on_client_reward(self, node: TowerClientNode, code: int, qty: int):
        item_name = get_item_name(code)
        self.accumulated_rewards[code] = self.accumulated_rewards.get(code, 0) + qty
        total_q = self.accumulated_rewards[code]
        self.log("REWARD", f"🎁 [{node.short_name}] Nhận thưởng: {item_name} (0x{code:04X}) x{qty}")

        def _upd():
            iid = str(code)
            vals = (item_name, f"0x{code:04X}", f"x{total_q}")
            if self.tree_rewards.exists(iid):
                self.tree_rewards.item(iid, values=vals)
            else:
                self.tree_rewards.insert("", "end", iid=iid, values=vals)
        self.root.after(0, _upd)

    def get_merged_alive_enemies(self):
        merged = set()
        for c in self.get_connected_clients():
            with c.enemies_lock:
                merged |= c.alive_enemies
        return merged

    def update_enemies_display(self):
        alive = sorted(self.get_merged_alive_enemies())
        txt = f"Quái còn sống ({len(alive)}): {', '.join(alive)}" if alive else "Quái còn sống: --"
        self.root.after(0, lambda: self.lbl_enemies.config(text=txt))

    # --------------------------------------------------------------------------
    # ENGINE CHIẾN ĐẤU & LEO THÁP 29 TẦNG THỜI GIAN THỰC
    # --------------------------------------------------------------------------
    def action_start_auto(self):
        if not self.get_connected_clients():
            messagebox.showwarning("Chưa kết nối", "Vui lòng kết nối ít nhất 1 cửa sổ game trước khi chạy!")
            return
        if self.auto_running:
            return

        try:
            start_f = max(1, min(29, int(self.spin_start_floor.get().strip())))
            end_f = max(start_f, min(29, int(self.spin_end_floor.get().strip())))
        except ValueError:
            start_f, end_f = 1, 29

        self.current_floor = start_f
        self.end_floor = end_f
        self.floors_cleared = 0
        self.start_time = time.time()
        self.auto_running = True
        self.stop_requested = False

        self.btn_start.config(state="disabled")
        self.btn_stop.config(state="normal")
        self._reset_floor_badges(start_f)

        self.auto_thread = threading.Thread(target=self._run_tower_loop, daemon=True)
        self.auto_thread.start()

    def action_stop_auto(self):
        if not self.auto_running:
            return
        self.stop_requested = True
        self.floor_battle_started.set()
        self.floor_battle_ended.set()
        self.log("WARN", "⚠️ Đang dừng Auto Tháp 29...")
        self.btn_stop.config(state="disabled")

    def _sleep_interruptible(self, seconds: float) -> bool:
        return self._sleep_wait(seconds, require_auto=True)

    def _sleep_wait(self, seconds: float, require_auto: bool = True) -> bool:
        elapsed = 0.0
        step = 0.05
        while elapsed < seconds:
            if require_auto and (self.stop_requested or not self.auto_running):
                return False
            time.sleep(min(step, seconds - elapsed))
            elapsed += step
        return True

    def get_merged_acked_actors(self):
        merged = set()
        for c in self.get_connected_clients():
            with c.ack_lock:
                merged |= c.acked_actors
        return merged

    def _pick_target_for_actor(self, node: TowerClientNode, actor_slot: int, skill_hex: str, floor: int, switch_floor: int, turn: int, alive_set: set):
        """
        Chọn mục tiêu khớp theo live_packet_log.txt:
        - Nếu skill == 75ea: Phòng thủ vào chính mình (actor_slot 04=Char / 03=Pet, hàng của bản thân).
        - bgdF02 Char (Slot 04, skill c53a): ưu tiên Hàng 1 -> Hàng 4 -> Hàng 2 -> Hàng 3 (0201 -> 0101 -> 0204...).
        - bgdF04 Char (Slot 04, skill 043b): ưu tiên Hàng 2 -> Hàng 3 -> Hàng 1 -> Hàng 4 (0202 -> 0102 -> 0203...).
        - bgdF02 & bgdF04 Pet (Slot 03, skill 1f3b): ưu tiên Hàng 3 -> Hàng 2 -> Hàng 4 -> Hàng 1 (0203 -> 0103...).
        - Các skill khác (T22+): ưu tiên PRIORITY_QUEUE.
        """
        my_row = node.get_row()
        if skill_hex == "75ea":
            return f"{actor_slot:02x}{my_row:02x}"

        if skill_hex == "c53a":
            pref_list = F02_CHAR_PRIORITY
        elif skill_hex == "043b":
            pref_list = F04_CHAR_PRIORITY
        elif skill_hex == "1f3b":
            pref_list = CARRY_PET_PRIORITY
        else:
            pref_list = PRIORITY_QUEUE

        if alive_set:
            for p in pref_list:
                if p in alive_set:
                    return p
            return sorted(alive_set)[0]

        return pref_list[0]

    def _run_tower_loop(self):
        self.log("PRIMARY", f"🚀 BẮT ĐẦU AUTO THÁP 29: Tầng {self.current_floor:02d} -> Tầng {self.end_floor:02d}")

        # Tự động lập tổ đội trước khi leo Tháp nếu bật tùy chọn và có >= 2 client
        if self.var_auto_party_on_start.get() and len(self.get_connected_clients()) >= 2:
            if not any(c.in_combat for c in self.get_connected_clients()):
                self._ensure_party_formed(max_rounds=2)

        self.log("INFO", "Hệ thống đang lắng nghe trận đánh Tháp. Hãy vào tầng đầu tiên (nếu chưa trong trận) — Auto sẽ tự đánh & leo liên tục!")

        while self.auto_running and not self.stop_requested and self.current_floor <= self.end_floor:
            floor = self.current_floor
            self._set_floor_badge(floor, THEME["yellow"], THEME["bg_dark"])
            self._update_header_stats(f"Tầng {floor:02d} / {self.end_floor:02d} (Chờ trận...)")

            # 1. Chờ bắt đầu trận đấu của tầng hiện tại
            if not self.in_floor_battle and not any(c.in_combat for c in self.get_connected_clients()):
                self.floor_battle_started.clear()
                while self.auto_running and not self.stop_requested:
                    if self.in_floor_battle or any(c.in_combat for c in self.get_connected_clients()):
                        self.in_floor_battle = True
                        break
                    time.sleep(0.1)

            if self.stop_requested or not self.auto_running:
                break

            # 2. Vòng lặp chiến đấu trong tầng
            self._set_floor_badge(floor, THEME["orange"], THEME["bg_dark"])
            try:
                switch_floor = int(self.spin_allout_floor.get().strip())
            except ValueError:
                switch_floor = 22

            phase_label = "Carry F02+F04" if floor < switch_floor else "Tổng Lực"
            self.log("STAGE", f"🏰 === TẦNG {floor:02d} ({phase_label}) ===")
            self._update_header_stats(f"Đang đánh Tầng {floor:02d} ({phase_label})")

            # 2a. Đồng bộ vào trận: chờ TẤT CẢ client đã kết nối đều nhận 0B FA (auto-detect Row)
            # và Op:0x34 Sub:0x01 (mở lượt 1), tối đa 2.5s; sau đó đợi 0.65s gom đủ 35 05 & thoát thoại 14 06
            sync_deadline = time.time() + 2.5
            while time.time() < sync_deadline:
                conn_all = self.get_connected_clients()
                if conn_all and all(c.in_combat and c.round_open_event.is_set() for c in conn_all):
                    break
                if not self._sleep_interruptible(0.1):
                    break
            if not self._sleep_interruptible(0.65):
                break

            turn = 1
            while self.auto_running and not self.stop_requested:
                connected = self.get_connected_clients()
                in_combat_nodes = [c for c in connected if c.in_combat]
                if not in_combat_nodes:
                    break

                if turn > 80:
                    self.log("WARN", f"[Tầng {floor:02d}] ⚠️ Vượt giới hạn an toàn 80 hiệp!")
                    break

                # Nếu đang có hoạt ảnh (Op:0x32) diễn ra -> TUYỆT ĐỐI không gửi lệnh đè lên hoạt ảnh!
                if any(c.battle_phase == "ANIMATING" for c in in_combat_nodes):
                    if not self._sleep_interruptible(0.2):
                        break
                    continue

                alive_set = self.get_merged_alive_enemies()
                self._update_header_stats(f"Tầng {floor:02d} - Hiệp {turn} ({phase_label})")

                # Chuẩn bị trạng thái trước khi gửi lệnh Hiệp N (đặt waiting_next_turn sớm để không lỡ nhịp nếu hiệp kết thúc cực nhanh)
                for node in in_combat_nodes:
                    node.turn_ready_event.clear()
                    node.round_open_event.clear()
                    node.saw_anim_this_turn = False
                    node.saw_round_clear = False
                    node.battle_phase = "INPUT"
                    node.waiting_next_turn = True
                    with node.ack_lock:
                        node.acked_actors.clear()

                # Gửi lệnh ra chiêu: Char (Slot 04) trước -> Pet (Slot 03) sau (đúng thứ tự thao tác thật trên WLO)
                planned_actions = []  # [(node, actor_slot, actor_row, skill_hex)]
                for node in in_combat_nodes:
                    if not node.in_combat:
                        continue
                    char_skill, pet_skill = node.get_skills_for_floor(floor, switch_floor)
                    my_row = node.get_row()

                    char_target = self._pick_target_for_actor(node, 4, char_skill, floor, switch_floor, turn, alive_set)
                    pkt_char = bytes.fromhex(f"320104{my_row:02x}{char_target}{char_skill}000000")
                    node.send_packet(pkt_char)
                    planned_actions.append((node, 4, my_row, char_skill))

                    if not self._sleep_interruptible(0.12):
                        break

                    pet_log_part = "Pet(Không)"
                    if node.has_pet_in_battle and node.in_combat:
                        pet_target = self._pick_target_for_actor(node, 3, pet_skill, floor, switch_floor, turn, alive_set)
                        pkt_pet = bytes.fromhex(f"320103{my_row:02x}{pet_target}{pet_skill}000000")
                        node.send_packet(pkt_pet)
                        planned_actions.append((node, 3, my_row, pet_skill))
                        pet_log_part = f"Pet[03]({pet_skill})->{pet_target}"
                        if not self._sleep_interruptible(0.08):
                            break

                    if turn == 1 or node.get_role() == "Carry" or floor >= switch_floor:
                        self.log(
                            "COMBAT",
                            f"  [{node.short_name}|R{my_row}] H{turn}: Char[04]({char_skill})->{char_target} | {pet_log_part}",
                        )

                if self.stop_requested or not self.auto_running:
                    break

                # XÁC NHẬN ACK (S->C Op:0x35 Sub:0x05 [03/04, row]) & GỬI LẠI ĐÚNG ĐƠN VỊ BỊ RỚT LỆNH
                expected_keys = {(slot, row) for (_, slot, row, _) in planned_actions}
                for retry_idx in range(2):
                    ack_deadline = time.time() + 1.1
                    while time.time() < ack_deadline:
                        if not self._sleep_interruptible(0.1):
                            break
                        cur_in = [c for c in self.get_connected_clients() if c.in_combat]
                        if not cur_in:
                            break
                        if any(c.saw_anim_this_turn or c.turn_ready_event.is_set() for c in cur_in):
                            break
                        if expected_keys.issubset(self.get_merged_acked_actors()):
                            break

                    cur_in = [c for c in self.get_connected_clients() if c.in_combat]
                    if not cur_in or self.stop_requested or not self.auto_running:
                        break
                    if any(c.saw_anim_this_turn or c.turn_ready_event.is_set() for c in cur_in):
                        break
                    acked = self.get_merged_acked_actors()
                    missing = [item for item in planned_actions if (item[1], item[2]) not in acked and item[0].in_combat]
                    if not missing:
                        break

                    alive_now = self.get_merged_alive_enemies()
                    for node, slot, row, sk in missing:
                        tgt = self._pick_target_for_actor(node, slot, sk, floor, switch_floor, turn, alive_now)
                        pkt = bytes.fromhex(f"3201{slot:02x}{row:02x}{tgt}{sk}000000")
                        node.send_packet(pkt)
                        unit_lbl = "Char[04]" if slot == 4 else "Pet[03]"
                        self.log("WARN", f"  🔁 [{node.short_name}|R{row}] Chưa thấy ACK cho {unit_lbl}({sk}) -> Gửi lại lần {retry_idx + 1} (-> {tgt})")
                        if not self._sleep_interruptible(0.10):
                            break

                # CHỜ HOẠT ẢNH KẾT THÚC & TÍN HIỆU MỞ LƯỢT MỚI CHÍNH XÁC (Op:0x34 Sub:0x01 sau Op:0x32 / 35 03)
                # KHÔNG bao giờ cắt ngang hoạt ảnh giữa chừng (Floor 4 có thể mất 12s+, tầng cao 20s+)!
                wait_start = time.time()
                first_ready_t = None
                while self.auto_running and not self.stop_requested:
                    if not self._sleep_interruptible(0.1):
                        break
                    cur_in = [c for c in self.get_connected_clients() if c.in_combat]
                    if not cur_in:
                        break

                    ready_nodes = [c for c in cur_in if c.turn_ready_event.is_set()]
                    if ready_nodes:
                        if first_ready_t is None:
                            first_ready_t = time.time()
                        # Chờ tất cả client cùng nhận Op:0x34 Sub:0x01 (tối đa +1.2s do độ lệch mạng giữa các acc)
                        if len(ready_nodes) == len(cur_in) or (time.time() - first_ready_t) >= 1.2:
                            # Đợi 0.45s cho toàn bộ gói Op:0x35 Sub:0x05 cập nhật quái còn sống đổ về đủ
                            self._sleep_interruptible(0.45)
                            break

                    # Failsafe chống kẹt: CHỈ kích hoạt nếu KHÔNG có hoạt ảnh nào suốt >= 24s
                    now = time.time()
                    max_anim_t = max((c.last_anim_time for c in cur_in), default=0.0)
                    idle_since_anim = (now - max_anim_t) if max_anim_t >= wait_start else (now - wait_start)
                    if (now - wait_start) >= 26.0 and idle_since_anim >= 24.0:
                        self.log("WARN", f"[Tầng {floor:02d}] ⚠️ Quá 26s chưa thấy mở lượt mới (không có hoạt ảnh) -> Chuyển sang hiệp {turn + 1}...")
                        break

                for node in self.get_connected_clients():
                    node.waiting_next_turn = False
                turn += 1

            if self.stop_requested or not self.auto_running:
                break

            # 3. Hậu xử lý sau khi thắng tầng
            self._set_floor_badge(floor, THEME["green"], THEME["bg_dark"])
            self.floors_cleared += 1
            self.log("SUCCESS", f"✨ Hoàn tất Tầng {floor:02d}! (Đã vượt {self.floors_cleared} tầng)")

            if not self._sleep_interruptible(0.8):
                break

            # 3a. Tự động vứt 4 món rác Tháp (đặc biệt sau tầng 5-8 hoặc bất cứ khi nào có trong túi)
            if self.var_auto_discard.get():
                self._discard_trash_all_clients(quiet_if_empty=(floor not in (5, 6, 7, 8)))

            # 3b. Tự động xuất chiến lại Pet nếu bị thu hồi
            if self.var_auto_resummon.get():
                self._resummon_pets_all_clients(quiet_if_ok=True)

            # 3c. Tự động đóng thoại thắng -> đi tới cổng chuyển tầng -> đi tới NPC & mở trận tầng kế tiếp
            if self.var_auto_dialog.get() and floor < self.end_floor and floor < TOTAL_FLOORS:
                self._send_floor_advance_dialog(floor, require_auto=True)

            # Đồng bộ số tầng kế tiếp theo Map ID thật nếu đã nhận được Op:0x0C, ngược lại +1
            leader = self.get_leader_node()
            if leader and leader.current_floor_from_map and leader.current_floor_from_map > floor:
                self.current_floor = leader.current_floor_from_map
            else:
                self.current_floor += 1

        self._on_auto_finished()

    # --------------------------------------------------------------------------
    # TIỆN ÍCH SAU TRẬN: DỌN RÁC, XUẤT PET, THOẠI CHUYỂN TẦNG
    # --------------------------------------------------------------------------
    def _on_toggle_discard_mode(self):
        enabled = self.var_auto_discard.get()
        if enabled:
            self.lbl_discard_state.config(text="[BẬT]", fg=THEME["green"])
            self.log("CLEAN", "🗑️ Chế độ tự động vứt rác Tháp: ĐÃ BẬT.")
        else:
            self.lbl_discard_state.config(text="[TẮT]", fg=THEME["red"])
            self.log("WARN", "🗑️ Chế độ tự động vứt rác Tháp: ĐÃ TẮT (giữ nguyên vật phẩm).")

    def _on_toggle_climb_mode(self):
        enabled = self.var_auto_dialog.get()
        if enabled:
            self.lbl_climb_state.config(text="[BẬT]", fg=THEME["green"])
            self.log("PRIMARY", "🧭 Tự động di chuyển qua cổng chuyển tầng & nói chuyện NPC: ĐÃ BẬT.")
        else:
            self.lbl_climb_state.config(text="[TẮT]", fg=THEME["red"])
            self.log("WARN", "🧭 Tự động chuyển tầng: ĐÃ TẮT (người chơi tự đi qua cổng & gặp NPC).")
    def _discard_trash_all_clients(self, quiet_if_empty: bool = False):
        total_freed = 0
        for node in self.get_connected_clients():
            try:
                res = node.script.exports_sync.readbag()
                if not res or not res.get("success"):
                    continue
                items = res.get("items", {})
                trash_slots = []
                for s_str, it in items.items():
                    code = it["code"]
                    if code in TOWER_TRASH_ITEMS:
                        trash_slots.append((int(s_str), code, it["qty"], TOWER_TRASH_ITEMS[code]))

                if not trash_slots:
                    if not quiet_if_empty:
                        self.log("CLEAN", f"[{node.short_name}] Túi đồ không có rác Tháp.")
                    continue

                for slot_num, code, qty, name in trash_slots:
                    self.log("CLEAN", f"🗑️ [{node.short_name}] Vứt Ô #{slot_num:02d}: {name} (0x{code:04X}) x{qty}")
                    node.send_packet(bytes([0x17, 0x03, slot_num, qty, 0x01]))
                    time.sleep(0.12)
                    node.send_packet(bytes([0x17, 0x7C, slot_num, qty, 0x02]))
                    time.sleep(0.18)
                    total_freed += 1
                    self.total_trash_discarded += 1
            except Exception as e:
                self.log("ERROR", f"[{node.short_name}] Lỗi dọn rác Tháp: {e}")

        if total_freed > 0:
            self._update_clean_label()

    def _resummon_pets_all_clients(self, quiet_if_ok: bool = False):
        resummoned = 0
        for node in self.get_connected_clients():
            try:
                info = node.script.exports_sync.readpetinfo()
                if not info or not info.get("success"):
                    continue
                if info.get("activeSlot", 0) > 0:
                    if not quiet_if_ok:
                        self.log("INFO", f"[{node.short_name}] Pet đang xuất chiến (Slot {info['activeSlot']}).")
                    continue

                # Chọn Pet ID: ưu tiên pet_id mặc định của acc nếu có trong danh sách, không thì chọn pet đầu tiên còn tồn tại
                pets = info.get("pets", [])
                target_pet_id = node.default_pet_id
                if pets:
                    ids = [p["id"] for p in pets]
                    if target_pet_id not in ids:
                        alive_pets = [p for p in pets if p.get("curHp", 0) > 0]
                        target_pet_id = alive_pets[0]["id"] if alive_pets else pets[0]["id"]

                if target_pet_id > 0:
                    pkt = bytes([0x13, 0x01]) + struct.pack("<I", target_pet_id)
                    node.send_packet(pkt)
                    self.log("CLEAN", f"🐾 [{node.short_name}] Pet đang thu hồi -> Gửi lệnh xuất chiến Pet ID {target_pet_id} (0x{target_pet_id:04X})!")
                    resummoned += 1
                    self.total_pets_resummoned += 1
                    time.sleep(0.25)
            except Exception as e:
                self.log("ERROR", f"[{node.short_name}] Lỗi kiểm tra/xuất lại Pet: {e}")

        if resummoned > 0:
            self._update_clean_label()

    def _close_post_battle_dialog(self, leader: TowerClientNode, require_auto: bool = True) -> bool:
        """Đóng hộp thoại sau khi thắng tầng bằng tín hiệu Op:0x14 (Sub 0x01/0x0A/0x08 -> 20 03)."""
        leader.dialog_prompt_event.clear()
        leader.dialog_ack_event.clear()
        leader.dialog_closed_event.clear()

        leader.send_packet(bytes.fromhex("1406"))
        quiet_ticks = 0
        for _ in range(8):
            wait_end = time.time() + 0.55
            while time.time() < wait_end:
                if leader.dialog_closed_event.is_set() or leader.dialog_prompt_event.is_set() or leader.dialog_ack_event.is_set():
                    break
                if not self._sleep_wait(0.05, require_auto):
                    return False

            if leader.dialog_closed_event.is_set():
                break

            if leader.dialog_prompt_event.is_set():
                quiet_ticks = 0
                leader.dialog_prompt_event.clear()
                leader.dialog_ack_event.clear()
                leader.send_packet(bytes.fromhex("20020e"))
                if not self._sleep_wait(0.22, require_auto):
                    return False
                leader.send_packet(bytes.fromhex("1406"))
            elif leader.dialog_ack_event.is_set():
                quiet_ticks = 0
                leader.dialog_ack_event.clear()
                leader.send_packet(bytes.fromhex("1406"))
            else:
                quiet_ticks += 1
                if quiet_ticks == 1:
                    leader.send_packet(bytes.fromhex("1406"))
                else:
                    break

        if not self._sleep_wait(0.20, require_auto):
            return False
        leader.send_packet(bytes.fromhex("2003"))
        return self._sleep_wait(0.20, require_auto)

    def _talk_npc_and_enter_battle(self, leader: TowerClientNode, require_auto: bool = True) -> bool:
        """
        Đối thoại với NPC tầng hiện tại (14 01 01 00) theo sự kiện thực từ Server:
        - Nhận S->C 14 01 có data[4] == 0x06 (hộp thoại Yes/No): gửi 20 02 0e -> 14 09 1e (Đồng ý) -> 14 06.
        - Nhận S->C 14 01 có data[4] != 0x06 (trang thoại chữ): gửi 20 02 0e -> 14 06.
        - Nhận S->C 14 0A (chờ xác nhận tiếp): gửi 14 06.
        - Thoát ngay lập tức khi bất kỳ client nào nhận 0B FA vào trận!
        """
        for attempt in range(2):
            if any(c.in_combat for c in self.get_connected_clients()):
                return True

            leader.dialog_prompt_event.clear()
            leader.dialog_ack_event.clear()
            leader.dialog_closed_event.clear()
            leader.last_dialog_type = None

            self.log("INFO", f"💬 [{leader.short_name}] Nói chuyện NPC tầng mới (14 01 01 00)...")
            leader.send_packet(bytes.fromhex("14010100"))

            got_any_response = False
            saw_choice = False
            deadline = time.time() + 9.5

            while time.time() < deadline:
                if any(c.in_combat for c in self.get_connected_clients()):
                    return True

                step_end = time.time() + 1.2
                while time.time() < step_end:
                    if any(c.in_combat for c in self.get_connected_clients()):
                        return True
                    if leader.dialog_prompt_event.is_set() or leader.dialog_ack_event.is_set() or leader.dialog_closed_event.is_set():
                        break
                    if not self._sleep_wait(0.05, require_auto):
                        return False

                if any(c.in_combat for c in self.get_connected_clients()):
                    return True

                if leader.dialog_prompt_event.is_set():
                    got_any_response = True
                    dtype = leader.last_dialog_type
                    leader.dialog_prompt_event.clear()
                    leader.dialog_ack_event.clear()

                    leader.send_packet(bytes.fromhex("20020e"))
                    if not self._sleep_wait(0.22, require_auto):
                        return False

                    if dtype == 0x06:
                        saw_choice = True
                        self.log("INFO", f"   ✔ [{leader.short_name}] Chọn xác nhận chiến đấu (14 09 1e)...")
                        leader.send_packet(bytes.fromhex("14091e"))
                        if not self._sleep_wait(0.15, require_auto):
                            return False
                        leader.send_packet(bytes.fromhex("1406"))
                    else:
                        leader.send_packet(bytes.fromhex("1406"))

                elif leader.dialog_ack_event.is_set():
                    got_any_response = True
                    leader.dialog_ack_event.clear()
                    if not self._sleep_wait(0.15, require_auto):
                        return False
                    leader.send_packet(bytes.fromhex("1406"))

                elif leader.dialog_closed_event.is_set():
                    leader.dialog_closed_event.clear()
                    # Đợi thêm 0.6s xem 0B FA có kịp đổ về ngay sau khi đóng thoại không
                    if not self._sleep_wait(0.6, require_auto):
                        return False
                    if any(c.in_combat for c in self.get_connected_clients()):
                        return True
                    break

                else:
                    # Timeout 1.2s chưa có phản hồi mới
                    if got_any_response:
                        leader.send_packet(bytes.fromhex("1406"))
                    else:
                        break

            if any(c.in_combat for c in self.get_connected_clients()):
                return True

            if attempt == 0 and not saw_choice:
                # Nhích thêm 1 bước sát NPC (522, 295) rồi thử nói chuyện lại
                self.log("WARN", f"🔁 [{leader.short_name}] Chưa mở được thoại NPC -> Bước sát thêm (522, 295) và thử lại...")
                d, x, y = TOWER_NPC_WALK_ALT
                leader.send_packet(build_walk_packet(d, x, y, leader.last_walk_b5))
                if not self._sleep_wait(1.2, require_auto):
                    return False

        return any(c.in_combat for c in self.get_connected_clients())

    def _send_floor_advance_dialog(self, floor: int, require_auto: bool = True):
        """
        Quy trình chuyển tầng trọn gói xác minh từ toàn bộ 29 tầng trong log:
        1. Đóng hộp thoại sau trận thắng (Op 0x14 -> 20 03).
        2. Đội trưởng đi tới cổng dịch chuyển (282, 115) (~4.7s) & kích hoạt cổng đúng ID tầng (14 08 0200 / 0100).
        3. Chờ xác nhận nạp bản đồ tầng mới (Op 0x0C / Op 0x16 Sub 0x04), tự thử cổng dự phòng & đi lại nếu chưa qua.
        4. Đợi 1.4s đồng bộ cả tổ đội -> đi thêm 1 đoạn tới NPC tầng mới (502, 315) (~1.8s).
        5. Nói chuyện NPC (14 01 01 00) và tự phản hồi thoại chữ (14 06) / hộp thoại xác nhận đánh (14 09 1e).
        """
        leader = self.get_leader_node()
        if not leader or not leader.is_connected():
            return

        next_floor = min(TOTAL_FLOORS, floor + 1)
        self._update_header_stats(f"Chuyển tầng {floor:02d} → {next_floor:02d}...")
        self.log("PRIMARY", f"🧭 [{leader.short_name}] Bắt đầu chuyển tầng {floor:02d} → {next_floor:02d}...")

        # 1. Đóng thoại chiến thắng
        if not self._close_post_battle_dialog(leader, require_auto=require_auto):
            return

        # Xác định Portal ID chính xác theo Map ID hiện tại (hoặc số tầng), kèm fallback
        primary_warp = None
        if leader.current_map_id in TOWER_MAP_INFO:
            _, primary_warp = TOWER_MAP_INFO[leader.current_map_id]
        if not primary_warp:
            primary_warp = TOWER_WARP_BY_FLOOR.get(floor, "0200") or "0200"
        fallback_warp = "0100" if primary_warp == "0200" else "0200"

        # 2. Đi bộ tới cổng dịch chuyển & warp sang tầng mới (tối đa 2 lần thử)
        warped = False
        for walk_attempt, (w_dir, wx, wy) in enumerate((TOWER_PORTAL_WALK, TOWER_PORTAL_WALK_ALT)):
            if any(c.in_combat for c in self.get_connected_clients()):
                return
            leader.map_loaded_event.clear()
            self.log("INFO", f"   🚶 [{leader.short_name}] Di chuyển tới cổng dịch chuyển ({wx}, {wy})...")
            leader.send_packet(build_walk_packet(w_dir, wx, wy, leader.last_walk_b5))

            # Chờ đi bộ tới sát cổng (~4.7s, thoát sớm nếu cổng tự hút qua map)
            walk_end = time.time() + 4.7
            while time.time() < walk_end:
                if leader.map_loaded_event.is_set():
                    warped = True
                    break
                if not self._sleep_wait(0.1, require_auto):
                    return

            if warped:
                break

            # Kích hoạt cổng: ưu tiên đúng Portal ID của tầng, nếu 1.8s chưa đổi map thì thử ID còn lại
            for warp_id in (primary_warp, fallback_warp):
                self.log("INFO", f"   🌀 [{leader.short_name}] Kích hoạt cổng dịch chuyển (14 08 {warp_id})...")
                leader.send_packet(bytes.fromhex(f"1408{warp_id}"))
                wait_warp = time.time() + 1.8
                while time.time() < wait_warp:
                    if leader.map_loaded_event.is_set():
                        warped = True
                        break
                    if not self._sleep_wait(0.1, require_auto):
                        return
                if warped:
                    break

            if warped:
                break
            if walk_attempt == 0:
                self.log("WARN", f"   🔁 [{leader.short_name}] Chưa thấy chuyển map -> Đóng thoại dư & bước lại tới cổng...")
                leader.send_packet(bytes.fromhex("1406"))
                leader.send_packet(bytes.fromhex("2003"))
                if not self._sleep_wait(0.4, require_auto):
                    return

        if not warped:
            self.log("WARN", f"⚠️ [{leader.short_name}] Chưa thấy tín hiệu lên tầng mới — vui lòng đi qua cổng thủ công, Auto vẫn đang chờ trận!")
            return

        # 3. Chờ 1.4s cho cả đội nạp map xong rồi đi thêm 1 đoạn tới NPC tầng mới
        self.log("SUCCESS", f"   ✨ [{leader.short_name}] Đã lên tầng mới! Chờ đồng bộ đội hình & tiến tới NPC...")
        if not self._sleep_wait(1.4, require_auto):
            return

        nd, nx, ny = TOWER_NPC_WALK
        self.log("INFO", f"   🚶 [{leader.short_name}] Di chuyển tới NPC tầng mới ({nx}, {ny})...")
        leader.send_packet(build_walk_packet(nd, nx, ny, leader.last_walk_b5))
        if not self._sleep_wait(1.8, require_auto):
            return

        # 4. Đối thoại với NPC để vào trận kế tiếp
        entered = self._talk_npc_and_enter_battle(leader, require_auto=require_auto)
        if not entered:
            self.log("WARN", f"⚠️ [{leader.short_name}] Chưa thấy vào trận sau đối thoại NPC — Auto tiếp tục chờ tín hiệu trận đấu.")

    def action_advance_floor_now(self):
        leader = self.get_leader_node()
        if not leader or not leader.is_connected():
            messagebox.showwarning("Chưa kết nối", "Vui lòng kết nối ít nhất 1 client (Đội trưởng) trước!")
            return
        if any(c.in_combat for c in self.get_connected_clients()):
            messagebox.showinfo("Đang chiến đấu", "Đang trong trận đánh, hãy chờ kết thúc trận rồi chuyển tầng!")
            return
        floor_now = leader.current_floor_from_map or self.current_floor
        threading.Thread(
            target=lambda: self._send_floor_advance_dialog(floor_now, require_auto=False),
            daemon=True,
        ).start()

    # --------------------------------------------------------------------------
    # NÚT THAO TÁC THỦ CÔNG
    # --------------------------------------------------------------------------
    def action_discard_trash_now(self):
        if not self.get_connected_clients():
            messagebox.showwarning("Chưa kết nối", "Vui lòng kết nối ít nhất 1 client trước!")
            return
        threading.Thread(target=lambda: self._discard_trash_all_clients(quiet_if_empty=False), daemon=True).start()

    def action_resummon_pets_now(self):
        if not self.get_connected_clients():
            messagebox.showwarning("Chưa kết nối", "Vui lòng kết nối ít nhất 1 client trước!")
            return
        threading.Thread(target=lambda: self._resummon_pets_all_clients(quiet_if_ok=False), daemon=True).start()

    def action_scan_bags_now(self):
        connected = self.get_connected_clients()
        if not connected:
            messagebox.showwarning("Chưa kết nối", "Vui lòng kết nối ít nhất 1 client trước!")
            return

        def _scan():
            for node in connected:
                try:
                    res = node.script.exports_sync.readbag()
                    if res and res.get("success"):
                        items = res.get("items", {})
                        trash_cnt = sum(1 for it in items.values() if it["code"] in TOWER_TRASH_ITEMS)
                        self.log("PRIMARY", f"🎒 [{node.short_name}] Túi đồ: {len(items)}/50 ô (Rác Tháp: {trash_cnt} ô)")
                        for s_num in sorted(int(k) for k in items.keys()):
                            it = items[str(s_num)]
                            mark = " [RÁC]" if it["code"] in TOWER_TRASH_ITEMS else ""
                            self.log("INFO", f"   • Ô #{s_num:02d}: {get_item_name(it['code'])} (0x{it['code']:04X}) x{it['qty']}{mark}")
                    else:
                        self.log("WARN", f"[{node.short_name}] Không đọc được mảng túi đồ RAM.")
                except Exception as e:
                    self.log("ERROR", f"[{node.short_name}] Lỗi quét túi: {e}")

        threading.Thread(target=_scan, daemon=True).start()

    # --------------------------------------------------------------------------
    # CẬP NHẬT UI
    # --------------------------------------------------------------------------
    def _set_floor_badge(self, floor: int, bg: str, fg: str):
        def _upd():
            lbl = self.floor_badges.get(floor)
            if lbl:
                lbl.config(bg=bg, fg=fg)
        self.root.after(0, _upd)

    def _reset_floor_badges(self, start_floor: int):
        def _upd():
            for f_num, lbl in self.floor_badges.items():
                if f_num < start_floor:
                    lbl.config(bg=THEME["bg_dark"], fg=THEME["green"])
                else:
                    lbl.config(bg=THEME["bg_sub"], fg=THEME["text_muted"])
        self.root.after(0, _upd)

    def _update_header_stats(self, text: str):
        self.root.after(0, lambda: self.lbl_stat_floor.config(text=text))

    def _update_clean_label(self):
        txt = f"Rác đã vứt: {self.total_trash_discarded} | Xuất Pet: {self.total_pets_resummoned}"
        self.root.after(0, lambda: self.lbl_stat_clean.config(text=txt))

    def _on_auto_finished(self):
        def _fin():
            self.auto_running = False
            self.btn_start.config(state="normal")
            self.btn_stop.config(state="disabled")
            elapsed = time.time() - self.start_time if self.start_time else 0
            self.lbl_stat_floor.config(text=f"Đã dừng | Vượt {self.floors_cleared} tầng ({elapsed:.0f}s)")
            self.log("PRIMARY", f"🏁 Phiên Auto Tháp 29 đã kết thúc! Tổng vượt: {self.floors_cleared} tầng trong {elapsed:.1f}s.")
        self.root.after(0, _fin)


# ==============================================================================
# ENTRY POINT
# ==============================================================================
def main():
    root = tk.Tk()
    app = WLOTower29AutoApp(root)

    def on_closing():
        if app.auto_running:
            if messagebox.askyesno("Đang chạy", "Tiến trình Auto Tháp 29 đang chạy. Bạn có chắc muốn dừng và thoát?"):
                app.action_stop_auto()
                app.action_detach_all()
                root.destroy()
        else:
            app.action_detach_all()
            root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_closing)
    root.mainloop()


if __name__ == "__main__":
    main()
