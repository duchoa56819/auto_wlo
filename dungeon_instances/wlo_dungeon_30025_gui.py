#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WLO AUTO INSTANCE 30025 - QUẢN LÝ PHỤ BẢN 30025 TỰ ĐỘNG
======================================================
Ứng dụng đồ họa tự động hóa 100% quy trình đi Phụ Bản ID 30025 (0x7549),
xây dựng dựa trên kiến trúc wlo_dungeon_30009_gui.py / wlo_dungeon_30014_gui.py
và dữ liệu gói tin thực tế (full_stage_packets.json & transitions_utf8.txt):

1. Tự động nhận diện và kết nối Frida Hook tới cửa sổ game (alogin-*.exe).
2. Tự động vào Sảnh Phụ Bản (Lobby), chọn Phụ bản 30025 (0x7549), bấm 'go' và bắt đầu.
3. Vượt qua liên tiếp 4 Ải chiến đấu:
   - Ải 1 (Khu Tây Nam):  Đi tới (2082, 2115) -> NPC 0x02 -> Menu Option 10 (0x0A).
   - Ải 2 (Khu Phía Tây): Đi tới (842, 1315)  -> NPC 0x03 -> Menu Option 10 (0x0A).
   - Ải 3 (Khu Phía Bắc): Đi tới (2182, 555)  -> NPC 0x04 -> Menu Option 14 (0x0E).
   - Ải 4 (Boss Đông Bắc): Đi tới (4122, 975) -> NPC 0x05 -> Menu Option 14 (0x0E).
4. Tự động quay về NPC trả thưởng tại (4182, 1875) -> NPC 0x01 (14010100) -> Menu Option 14 (0x0E)
   để nhận trọn bộ phần thưởng: 0xCC54 (x5), Capsule3 (0x8526 x1), MagicalEgg (0x855E x2).
5. Tự động cắn thuốc hồi phục HP/SP cho Nhân vật và Pet sau mỗi vòng.
6. Chiến đấu thông minh: tự động đọc lưới quái còn sống (Op 0x35 Sub 0x05/0x03),
   tách mục tiêu Hàng 2 (Pet) & Hàng 3 (Char) tối ưu sát thương và tự fallback khi còn ít quái;
   hỗ trợ cả chiêu phòng thủ 75ea (tự chọn mục tiêu bản thân).
"""

import os
import sys
import time
import json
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
DUNGEON_ID = 30025
DUNGEON_HEX_LE = "497500"  # 30025 = 0x7549 -> Little-Endian 49 75 00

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

# Tự động tìm wlo_items_database.json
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

KNOWN_REWARDS = {
    0xCC54: "🎁 Phần Thưởng 30025 (0xCC54)",
    0x8526: "💊 Viên Nhộng 3 (Capsule3)",
    0x855E: "🥚 Trứng Phép Thuật (MagicalEgg)",
}

# Thứ tự ưu tiên chọn mục tiêu quái (Col 01/02, Row 01..04)
PET_TARGET_PRIORITY = ["0102", "0202", "0103", "0203", "0101", "0201", "0104", "0204"]
CHAR_TARGET_PRIORITY = ["0203", "0103", "0202", "0102", "0204", "0104", "0201", "0101"]


def get_item_name(code_int):
    code_hex = f"0x{code_int:04X}"
    if code_hex in ITEM_DB and ITEM_DB[code_hex].get("name"):
        return ITEM_DB[code_hex]["name"]
    if code_int in KNOWN_REWARDS:
        return KNOWN_REWARDS[code_int]
    return code_hex


# ==============================================================================
# DỮ LIỆU LỘ TRÌNH 4 ẢI + NPC TRẢ THƯỞNG (TRÍCH XUẤT TỪ CAPTURE THỰC TẾ 30025)
# ==============================================================================
STAGES_CONFIG = [
    {
        "num": 1,
        "name": "Ải 1: Cổng Tây Nam",
        "pos": "(2082, 2115)",
        "opt": "NPC 02 | Opt 10",
        "rounds": "Auto hiệp",
        "walk": [
            "0601056a107f08b0e0",
            "060103f20f1b08b0ee",
            "060102b60f1b08b0cb",
            "060102c60ef307b0d9",
            "0601013a0eb707b0db",
            "060101ea0d7b07b0ca",
            "0601019a0d5307b0f3",
            "0601015e0d1707b0d5",
            "060101220def06b0ca",
            "060101d20cdb06b0e3",
            "0601016e0cc706b0f3",
            "0601021e0cdb06b0ca",
            "060102ce0bef06b0d0",
            "0601037e0b5307b0e1",
            "060103560b7b07b0d3",
            "060103420b7b07b0fd",
            "0601032e0b8f07b0df",
            "060103060ba307b0df",
            "060103f20aa307b0cb",
            "060103ca0acb07b0db",
            "0601037a0adf07b0ff",
            "0601033e0a0708b0cb",
            "060103ee092f08b0d6",
            "060103b2095708b0dc",
            "0601038a096b08b0f4",
            "06010376099308b0ed",
            "06010326099308b0cc",
            "060102ae087f08b0ea",
            "0601025e084308b0e1",
            "06010222084308b0fb",
        ],
        "trigger": [
            ("14010200", 0.30),
            ("20020a", 0.35),
            ("1406", 0.25),
            ("20020a", 0.35),
            ("1406", 0.25),
            ("1406", 0.20),
        ],
        "post_packets": ["1406", "20020a", "1406", "1406", "1406", "2003"],
    },
    {
        "num": 2,
        "name": "Ải 2: Khu Phía Tây",
        "pos": "(842, 1315)",
        "opt": "NPC 03 | Opt 10",
        "rounds": "Auto hiệp",
        "walk": [
            "06010612092f08b0cb",
            "0601078a091b08b0ed",
            "060107ee090708b0f4",
            "0601072a0acb07b0f6",
            "060107520ab707b0dc",
            "060107660aa307b0e1",
            "060107a20a8f07b0f5",
            "060107f20a6707b0e2",
            "0601072e0b5307b0d5",
            "0601076a0b2b07b0e0",
            "060107a60b1707b0d5",
            "060107e20b0307b0ee",
            "060107320cdb06b0f6",
            "060107320cb306b0c9",
            "0601075a0c8b06b0da",
            "0601001e0c3b06b0cd",
            "0601017e0bff05b0e6",
            "060101420beb05b0dd",
            "0601011a0beb05b0e8",
            "060101060bd705b0d2",
            "060101de0ad705b0f1",
            "060101b60ac305b0f1",
            "060101a20ac305b0ed",
            "0601017a0aaf05b0e7",
            "0601013e0a9b05b0f3",
            "0601012a0a8705b0ca",
            "060101160a8705b0d6",
            "060101ee097305b0e0",
            "060101da095f05b0e6",
            "060101c6095f05b0d0",
            "0601019e094b05b0cb",
            "0601018a094b05b0e2",
            "06010162093705b0e4",
            "0601014e092305b0fa",
            "0601013a092305b0ce",
            "06010112090f05b0cb",
            "060101fe080f05b0f1",
            "060101d608fb04b0e9",
            "060101ae08e704b0ee",
            "0601019a08d304b0eb",
            "0601018608d304b0e1",
            "0601017208bf04b0ee",
            "0601014a08ab04b0fe",
            "06010136089704b0cd",
            "06010122089704b0cd",
            "0601010e088304b0c9",
            "060101fa076f04b0f5",
            "060101d2075b04b0e8",
            "060101be075b04b0c9",
            "0601016e074704b0d0",
            "06010146074704b0f1",
            "060102e2066f04b0d9",
            "06010292069704b0f2",
            "0601027e06bf04b0e7",
            "0601025606d304b0f5",
            "0601034206e704b0e0",
            "0601031a06fb04b0d4",
            "06010306060f05b0d5",
            "060103f2050f05b0d2",
            "060103ca052305b0f3",
            "060103a2052305b0e4",
            "0601037a053705b0d0",
            "06010366053705b0e2",
            "06010352054b05b0da",
            "06010302055f05b0db",
            "060102b2047305b0d3",
            "06010276048705b0e8",
            "06010226045f05b0d2",
            "0601013a043705b0eb",
            "06010212043705b0ea",
            "060102c2032305b0d6",
            "0601024a032305b0ef",
        ],
        "trigger": [
            ("14010300", 0.30),
            ("20020a", 0.35),
            ("1406", 0.25),
            ("20020a", 0.35),
            ("1406", 0.25),
            ("1406", 0.20),
        ],
        "post_packets": ["1406", "20020a", "1406", "1406", "1406", "2003"],
    },
    {
        "num": 3,
        "name": "Ải 3: Khu Phía Bắc",
        "pos": "(2182, 555)",
        "opt": "NPC 04 | Opt 14",
        "rounds": "Auto hiệp",
        "walk": [
            "06010526048705b0f9",
            "0601068a048705b0dd",
            "060105b2049b05b0f0",
            "060105da049b05b0d9",
            "06010602059b05b0ea",
            "0601062a058705b0da",
            "06010652058705b0df",
            "0601067a057305b0f8",
            "0601068e057305b0db",
            "060106b6055f05b0f5",
            "060106ca055f05b0f9",
            "060106f2054b05b0cd",
            "0601061a063705b0f2",
            "0601062e063705b0f5",
            "06010656062305b0f9",
            "0601075606fb04b0fa",
            "0601076a06fb04b0e2",
            "0601079206e704b0e3",
            "0601079206d304b0e0",
            "060107a606bf04b0dd",
            "060107ba06d304b0ff",
            "060107f606bf04b0fc",
            "0601071e07ab04b0f5",
            "06010732079704b0d7",
            "0601075a078304b0f4",
            "0601076e078304b0e1",
            "06010782076f04b0ef",
            "060107aa075b04b0fc",
            "060107be075b04b0dd",
            "060107d2074704b0f0",
            "060107fa074704b0e3",
            "0601070e083304b0f6",
            "06010736083304b0fc",
            "06010736081f04b0fa",
            "06010736080b04b0cc",
            "0601074a08f703b0ca",
            "0601075e08e303b0d8",
            "0601078608cf03b0ff",
            "0601079a08bb03b0ef",
            "060107ae08bb03b0d0",
            "060107c208a703b0ce",
            "060107d6089303b0f9",
            "060107ea087f03b0e1",
            "060107fe086b03b0e2",
            "060107ea081b03b0d6",
            "060107fe080703b0d8",
            "060100fe08df02b0ff",
            "060100ea08b702b0d4",
            "060100c2088f02b0df",
            "060100ae086702b0e2",
            "0601009a085302b0f4",
            "06010086082b02b0d5",
        ],
        "trigger": [
            ("14010400", 0.30),
            ("20020e", 0.35),
            ("1406", 0.25),
            ("1406", 0.20),
        ],
        "post_packets": ["1406", "20020e", "1406", "1406", "1406", "2003"],
    },
    {
        "num": 4,
        "name": "Ải 4: BOSS & Thưởng",
        "pos": "(4122, 975)",
        "opt": "NPC 05 | Opt 14",
        "rounds": "Auto Boss + Quà",
        "walk": [
            "0601052609a302b0e2",
            "0601069e097b02b0ca",
            "060106da097b02b0e5",
            "060106160a6702b0da",
            "0601063e0a6702b0fd",
            "060106660a6702b0e9",
            "0601067a0a6702b0e1",
            "060106a20a6702b0c9",
            "060106b60a6702b0f1",
            "0601061a0b8f02b0dd",
            "060106560ba302b0cb",
            "060106a60bb702b0ca",
            "060105f60bdf02b0ce",
            "0601055a0c0703b0f6",
            "060105aa0c2f03b0ed",
            "0601050e0d5703b0cc",
            "060105720d7f03b0cf",
            "060105c20da703b0ce",
            "060105120ecf03b0e1",
            "060105760ef703b0d9",
            "060105b20e0b04b0db",
            "060105020f3304b0d4",
            "0601063e0f1f04b0db",
            "0601067a0f1f04b0f7",
            "0601068e0fe303b0d9",
            "060106b60fe303b0c9",
            "060106de0fcf03b0c8",
            "0601060610cf03b0ce",
            "0601061a10cf03b0cd",
        ],
        "trigger": [
            ("14010500", 0.30),
            ("20020e", 0.35),
            ("1406", 0.25),
            ("20020e", 0.35),
            ("1406", 0.25),
            ("1406", 0.20),
        ],
        "post_packets": ["1406", "20020e", "1406", "1406", "1406", "2003"],
    },
]

# Lộ trình quay về NPC trả thưởng 0x01 tại (4182, 1875) sau khi hạ Boss Ải 4
REWARD_WALK_PATH = [
    "0601037a0f1f04b0e7",
    "060103160f4704b0df",
    "060102da0e3304b0cc",
    "0601024e0ef703b0d9",
    "060101c20da703b0e5",
    "060101220d6b03b0d9",
    "060101960c1b03b0f5",
    "060101320cdf02b0fc",
    "060101ba0bb702b0cf",
    "060101420ba302b0ce",
    "060102f20aa302b0fb",
    "0601027a0adf02b0fb",
    "0601032a0a1b03b0f4",
    "06010376097f03b0d4",
    "060103fe08bb03b0cc",
    "0601039a08f703b0d3",
    "06010336081f04b0d5",
    "0601045e086f04b0e6",
    "060105ae089704b0e5",
    "060106ea08bf04b0d5",
    "0601052609d304b0f2",
    "0601059e09fb04b0f5",
    "060106020a2305b0ff",
    "0601052a0a4b05b0c9",
    "0601058e0a7305b0f6",
    "060106f20a9b05b0e5",
    "060105060bd705b0d8",
    "0601056a0bff05b0e0",
    "060105ce0b2706b0fc",
    "0601060a0c2706b0f0",
    "0601051e0c4f06b0ca",
    "060105820c7706b0f2",
    "060105e60c9f06b0ed",
    "060106220db306b0ea",
    "060105360ddb06b0ff",
    "060105c20d1707b0fa",
    "0601053a0e5307b0ea",
    "0601059e0e7b07b0e1",
    "060105020fb707b0ea",
    "060106520f8f07b0c8",
    "060107ca0f3f07b0e3",
    "0601072e101707b0ef",
    "06010656101707b0f4",
    "06010656105307b0e1",
]


# ==============================================================================
# HÀM MÃ HÓA & ĐÓNG GÓI GIAO THỨC WLO
# ==============================================================================
def pack_wlo_packet(body_bytes):
    """Đóng gói Magic Header 0xF4 0x44, uint16 LE Length và XOR 0xAD."""
    header = struct.pack("<HH", 0x44F4, len(body_bytes))
    plain = header + body_bytes
    return bytes(b ^ 0xAD for b in plain)


def unpack_wlo_stream(raw_bytes, buffer):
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
# FRIDA JAVASCRIPT CODE (NATIVE HOOK & PACKET SENDER)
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

function readBagMemory() {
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
                    if (cnt >= 2) {
                        var ratio50 = count50 / cnt;
                        if (ratio50 < 0.70) {
                            candidates.push({ base: base, count: cnt, items: items });
                        }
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
    return {success: true, items: candidates[0].items};
}

rpc.exports = {
    getsocket: function() { return scanActiveSocket(); },
    sendraw: function(hex) { return doSendRaw(hex); },
    readbag: function() { return readBagMemory(); }
};
"""


# ==============================================================================
# LỚP ĐIỀU KHIỂN CHÍNH CỦA GIAO DIỆN (MAIN APPLICATION)
# ==============================================================================
class WLODungeon30025App:
    def __init__(self, root):
        self.root = root
        self.root.title("WLO AUTO INSTANCE 30025 - QUẢN LÝ PHỤ BẢN TỰ ĐỘNG")
        self.root.geometry("1040x830")
        self.root.minsize(950, 720)
        self.root.configure(bg=THEME["bg_dark"])

        # Biến điều khiển phiên làm việc
        self.frida_session = None
        self.frida_script = None
        self.selected_pid = None
        self.selected_proc_name = ""
        self.active_socket = -1
        self.char_id = None

        # Bộ đệm bóc tách gói tin
        self.c2s_buf = bytearray()
        self.s2c_buf = bytearray()
        self.last_packet_sig = None
        self.last_packet_time = 0

        # Sự kiện máy trạng thái (State Machine Events)
        self.in_combat = False
        self.combat_started_event = threading.Event()
        self.combat_ended_event = threading.Event()
        self.turn_ready_event = threading.Event()
        self.waiting_next_turn = False
        self.alive_enemies = set()
        self.enemies_lock = threading.Lock()
        self.map_loaded_event = threading.Event()
        self.reward_received_event = threading.Event()

        # Biến điều khiển tiến trình tự động
        self.auto_running = False
        self.stop_requested = False
        self.auto_thread = None

        # Thống kê phần thưởng & lượt chạy
        self.stats_rounds_completed = 0
        self.stats_total_rounds = 1
        self.stats_start_time = None
        self.stats_round_start = None
        self.stats_rewards = {
            0xCC54: 0,  # Phần thưởng chính 30025 (x5)
            0x8526: 0,  # Capsule3 (x1)
            0x855E: 0,  # MagicalEgg (x2)
            "other": 0,
        }

        # Thiết lập giao diện người dùng
        self._setup_styles()
        self._build_ui()

        # Quét danh sách tiến trình lúc mở app
        self.root.after(300, self.action_refresh_processes)

    # --------------------------------------------------------------------------
    # THIẾT KẾ GIAO DIỆN (UI STYLES & BUILD)
    # --------------------------------------------------------------------------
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
        self.style.configure("Muted.TLabel", background=THEME["bg_card"], foreground=THEME["text_muted"], font=FONT_BODY)
        self.style.configure("Title.TLabel", background=THEME["bg_dark"], foreground=THEME["primary"], font=FONT_TITLE)

        self.style.configure("TCombobox", fieldbackground=THEME["bg_sub"], background=THEME["bg_card"], foreground=THEME["text_main"])

    def _build_ui(self):
        # 1. HEADER BAR
        header_frame = tk.Frame(self.root, bg=THEME["bg_dark"], pady=8, padx=12)
        header_frame.pack(fill="x", side="top")

        lbl_title = tk.Label(
            header_frame,
            text="⚡ WLO AUTO PHỤ BẢN 30025 (0x7549) - QUẢN LÝ TỰ ĐỘNG",
            font=FONT_TITLE,
            fg=THEME["primary"],
            bg=THEME["bg_dark"],
        )
        lbl_title.pack(side="left")

        lbl_sub = tk.Label(
            header_frame,
            text="Engine Frida | Lộ trình 4 Ải + Nhận Thưởng Tự Động",
            font=FONT_BODY,
            fg=THEME["text_muted"],
            bg=THEME["bg_dark"],
        )
        lbl_sub.pack(side="right", padx=5)

        # 2. KHUNG CHỌN TIẾN TRÌNH & TRẠNG THÁI
        proc_frame = tk.LabelFrame(
            self.root,
            text="  🖥️ KẾT NỐI TIẾN TRÌNH CLIENT GAME  ",
            bg=THEME["bg_card"],
            fg=THEME["primary"],
            font=FONT_HEADER,
            padx=10,
            pady=8,
        )
        proc_frame.pack(fill="x", padx=12, pady=(6, 4))

        tk.Label(proc_frame, text="Chọn Cửa Sổ Game:", bg=THEME["bg_card"], fg=THEME["text_main"]).grid(
            row=0, column=0, sticky="w", padx=4, pady=2
        )
        self.combo_procs = ttk.Combobox(proc_frame, state="readonly", width=32, font=FONT_MONO)
        self.combo_procs.grid(row=0, column=1, padx=4, pady=2)

        self.btn_refresh = tk.Button(
            proc_frame,
            text="🔄 Làm Mới",
            bg=THEME["bg_sub"],
            fg=THEME["text_main"],
            relief="flat",
            padx=8,
            pady=2,
            command=self.action_refresh_processes,
        )
        self.btn_refresh.grid(row=0, column=2, padx=4, pady=2)

        self.btn_attach = tk.Button(
            proc_frame,
            text="⚡ Kết Nối (Attach)",
            bg=THEME["primary"],
            fg=THEME["bg_dark"],
            font=FONT_BODY_BOLD,
            relief="flat",
            padx=12,
            pady=2,
            command=self.action_toggle_attach,
        )
        self.btn_attach.grid(row=0, column=3, padx=6, pady=2)

        self.lbl_status_sock = tk.Label(
            proc_frame, text="● Chưa kết nối", bg=THEME["bg_card"], fg=THEME["red"], font=FONT_BODY_BOLD
        )
        self.lbl_status_sock.grid(row=0, column=4, sticky="w", padx=12, pady=2)

        self.lbl_char_info = tk.Label(
            proc_frame, text="Nhân vật: Chưa nhận diện", bg=THEME["bg_card"], fg=THEME["text_muted"]
        )
        self.lbl_char_info.grid(row=0, column=5, sticky="w", padx=6, pady=2)

        # 3. BẢNG THEO DÕI 4 ẢI CHIẾN ĐẤU (1 HÀNG x 4 CỘT)
        stages_box = tk.LabelFrame(
            self.root,
            text="  🗺️ TIẾN ĐỘ 4 ẢI PHỤ BẢN 30025  ",
            bg=THEME["bg_card"],
            fg=THEME["primary"],
            font=FONT_HEADER,
            padx=8,
            pady=8,
        )
        stages_box.pack(fill="x", padx=12, pady=4)

        self.stage_cards = []
        for i, s in enumerate(STAGES_CONFIG):
            card = tk.Frame(stages_box, bg=THEME["bg_sub"], relief="ridge", bd=1, padx=6, pady=6)
            card.grid(row=0, column=i, sticky="nsew", padx=4, pady=2)
            stages_box.columnconfigure(i, weight=1)

            lbl_name = tk.Label(card, text=s["name"], bg=THEME["bg_sub"], fg=THEME["text_main"], font=FONT_BODY_BOLD)
            lbl_name.pack(anchor="w")

            lbl_subinfo = tk.Label(
                card,
                text=f"Tọa độ: {s['pos']}\n{s['opt']} | {s['rounds']}",
                bg=THEME["bg_sub"],
                fg=THEME["text_muted"],
                font=FONT_MONO_SMALL,
                justify="left",
            )
            lbl_subinfo.pack(anchor="w", pady=(2, 4))

            lbl_badge = tk.Label(
                card,
                text="Chờ...",
                bg=THEME["bg_card"],
                fg=THEME["text_muted"],
                font=FONT_BODY_BOLD,
                padx=6,
                pady=2,
            )
            lbl_badge.pack(fill="x")

            self.stage_cards.append({"frame": card, "badge": lbl_badge, "data": s})

        # 4. KHUNG CẤU HÌNH & THỐNG KÊ (SPLIT 2 CỘT)
        mid_container = tk.Frame(self.root, bg=THEME["bg_dark"])
        mid_container.pack(fill="x", padx=12, pady=4)
        mid_container.columnconfigure(0, weight=1)
        mid_container.columnconfigure(1, weight=1)

        # CỘT TRÁI: CẤU HÌNH THÔNG MINH
        cfg_box = tk.LabelFrame(
            mid_container,
            text="  ⚙️ CẤU HÌNH THÔNG MINH  ",
            bg=THEME["bg_card"],
            fg=THEME["primary"],
            font=FONT_HEADER,
            padx=10,
            pady=6,
        )
        cfg_box.grid(row=0, column=0, sticky="nsew", padx=(0, 4))

        r_grid = 0
        tk.Label(cfg_box, text="Số vòng lặp (Loops):", bg=THEME["bg_card"], fg=THEME["text_main"]).grid(
            row=r_grid, column=0, sticky="w", pady=3
        )
        self.spin_loops = tk.Spinbox(
            cfg_box, from_=1, to=999, width=8, bg=THEME["bg_sub"], fg=THEME["text_main"], font=FONT_BODY_BOLD
        )
        self.spin_loops.delete(0, "end")
        self.spin_loops.insert(0, "1")
        self.spin_loops.grid(row=r_grid, column=1, sticky="w", padx=6, pady=3)
        tk.Label(
            cfg_box, text="(1 = Chạy 1 lần, 99 = Cày cuốc)", bg=THEME["bg_card"], fg=THEME["text_muted"], font=FONT_MONO_SMALL
        ).grid(row=r_grid, column=2, sticky="w")

        # Tốc độ di chuyển
        r_grid += 1
        tk.Label(cfg_box, text="Tốc độ di chuyển:", bg=THEME["bg_card"], fg=THEME["text_main"]).grid(
            row=r_grid, column=0, sticky="w", pady=3
        )
        self.combo_move_speed = ttk.Combobox(
            cfg_box,
            state="readonly",
            width=16,
            font=FONT_BODY_BOLD,
            values=["3.0x (Siêu tốc - x3)", "2.0x (Nhanh - x2)", "1.0x (Chuẩn - x1)"],
        )
        self.combo_move_speed.current(0)
        self.combo_move_speed.grid(row=r_grid, column=1, sticky="w", padx=6, pady=3)
        tk.Label(
            cfg_box, text="⚡ Điều chỉnh delay mỗi bước đi", bg=THEME["bg_card"], fg=THEME["green"], font=FONT_MONO_SMALL
        ).grid(row=r_grid, column=2, sticky="w")

        # Tự động cắn thuốc hồi phục
        r_grid += 1
        self.var_auto_heal = tk.BooleanVar(value=True)
        chk_heal = tk.Checkbutton(
            cfg_box,
            text="Tự động cắn thuốc hồi phục",
            variable=self.var_auto_heal,
            bg=THEME["bg_card"],
            fg=THEME["text_main"],
            selectcolor=THEME["bg_dark"],
            activebackground=THEME["bg_card"],
            activeforeground=THEME["primary"],
        )
        chk_heal.grid(row=r_grid, column=0, sticky="w", pady=3)

        heal_frame = tk.Frame(cfg_box, bg=THEME["bg_card"])
        heal_frame.grid(row=r_grid, column=1, columnspan=2, sticky="w")

        tk.Label(heal_frame, text="Ô #:", bg=THEME["bg_card"], fg=THEME["text_main"]).pack(side="left")
        self.spin_heal_slot = tk.Spinbox(
            heal_frame, from_=1, to=50, width=3, bg=THEME["bg_sub"], fg=THEME["text_main"], font=FONT_BODY_BOLD
        )
        self.spin_heal_slot.delete(0, "end")
        self.spin_heal_slot.insert(0, "4")
        self.spin_heal_slot.pack(side="left", padx=2)

        tk.Label(heal_frame, text="Lần:", bg=THEME["bg_card"], fg=THEME["text_main"]).pack(side="left", padx=(4, 0))
        self.spin_heal_count = tk.Spinbox(
            heal_frame, from_=1, to=5, width=3, bg=THEME["bg_sub"], fg=THEME["text_main"], font=FONT_BODY_BOLD
        )
        self.spin_heal_count.delete(0, "end")
        self.spin_heal_count.insert(0, "1")
        self.spin_heal_count.pack(side="left", padx=2)

        tk.Label(heal_frame, text="Pet #:", bg=THEME["bg_card"], fg=THEME["text_main"]).pack(side="left", padx=(4, 0))
        self.spin_pet_idx = tk.Spinbox(
            heal_frame, from_=1, to=4, width=3, bg=THEME["bg_sub"], fg=THEME["gold"], font=FONT_BODY_BOLD
        )
        self.spin_pet_idx.delete(0, "end")
        self.spin_pet_idx.insert(0, "2")
        self.spin_pet_idx.pack(side="left", padx=2)

        # Mã chiêu thức (Skill Hex)
        r_grid += 1
        tk.Label(cfg_box, text="Mã chiêu Char:", bg=THEME["bg_card"], fg=THEME["text_main"]).grid(
            row=r_grid, column=0, sticky="w", pady=3
        )
        self.entry_char_skill = tk.Entry(
            cfg_box, width=8, bg=THEME["bg_sub"], fg=THEME["gold"], font=FONT_MONO, insertbackground=THEME["text_main"]
        )
        self.entry_char_skill.insert(0, "1f3b")
        self.entry_char_skill.grid(row=r_grid, column=1, sticky="w", padx=6, pady=3)
        tk.Label(
            cfg_box, text="1F3B (Hỏa Long) | 75EA (Thủ)", bg=THEME["bg_card"], fg=THEME["text_muted"], font=FONT_MONO_SMALL
        ).grid(row=r_grid, column=2, sticky="w")

        r_grid += 1
        tk.Label(cfg_box, text="Mã chiêu Pet:", bg=THEME["bg_card"], fg=THEME["text_main"]).grid(
            row=r_grid, column=0, sticky="w", pady=3
        )
        self.entry_pet_skill = tk.Entry(
            cfg_box, width=8, bg=THEME["bg_sub"], fg=THEME["gold"], font=FONT_MONO, insertbackground=THEME["text_main"]
        )
        self.entry_pet_skill.insert(0, "043b")
        self.entry_pet_skill.grid(row=r_grid, column=1, sticky="w", padx=6, pady=3)
        tk.Label(
            cfg_box, text="043B (Pet Hỏa) | 212B (Quét)", bg=THEME["bg_card"], fg=THEME["text_muted"], font=FONT_MONO_SMALL
        ).grid(row=r_grid, column=2, sticky="w")

        # CỘT PHẢI: BẢNG THỐNG KÊ & PHẦN THƯỞNG
        stats_box = tk.LabelFrame(
            mid_container,
            text="  🎁 THỐNG KÊ PHẦN THƯỞNG & VÒNG CHẠY  ",
            bg=THEME["bg_card"],
            fg=THEME["primary"],
            font=FONT_HEADER,
            padx=10,
            pady=6,
        )
        stats_box.grid(row=0, column=1, sticky="nsew", padx=(4, 0))

        stat_left = tk.Frame(stats_box, bg=THEME["bg_card"])
        stat_left.pack(side="left", fill="both", expand=True)

        self.lbl_stat_rounds = tk.Label(
            stat_left, text="Tiến độ: Vòng 0 / 1", bg=THEME["bg_card"], fg=THEME["primary"], font=FONT_BODY_BOLD
        )
        self.lbl_stat_rounds.pack(anchor="w", pady=2)

        self.lbl_stat_time = tk.Label(
            stat_left, text="Thời gian: 00:00 (TB: --)", bg=THEME["bg_card"], fg=THEME["text_muted"], font=FONT_MONO_SMALL
        )
        self.lbl_stat_time.pack(anchor="w", pady=2)

        self.lbl_stat_enemies = tk.Label(
            stat_left, text="Quái còn sống: --", bg=THEME["bg_card"], fg=THEME["cyan"], font=FONT_MONO_SMALL
        )
        self.lbl_stat_enemies.pack(anchor="w", pady=2)

        stat_right = tk.Frame(stats_box, bg=THEME["bg_card"])
        stat_right.pack(side="right", fill="both", expand=True)

        self.lbl_stat_cc54 = tk.Label(
            stat_right, text="🎁 Vật phẩm 0xCC54: 0", bg=THEME["bg_card"], fg=THEME["green"], font=FONT_BODY_BOLD
        )
        self.lbl_stat_cc54.pack(anchor="w", pady=1)

        self.lbl_stat_cap3 = tk.Label(
            stat_right, text="💊 Capsule3 (0x8526): 0", bg=THEME["bg_card"], fg=THEME["gold"], font=FONT_BODY
        )
        self.lbl_stat_cap3.pack(anchor="w", pady=1)

        self.lbl_stat_egg = tk.Label(
            stat_right, text="🥚 MagicalEgg (0x855E): 0", bg=THEME["bg_card"], fg=THEME["magenta"], font=FONT_BODY
        )
        self.lbl_stat_egg.pack(anchor="w", pady=1)

        self.lbl_stat_other = tk.Label(
            stat_right, text="📦 Đạo cụ khác: 0", bg=THEME["bg_card"], fg=THEME["text_muted"], font=FONT_BODY
        )
        self.lbl_stat_other.pack(anchor="w", pady=1)

        # 5. THANH ĐIỀU KHIỂN CHÍNH
        ctl_bar = tk.Frame(self.root, bg=THEME["bg_dark"], pady=4)
        ctl_bar.pack(fill="x", padx=12, pady=4)

        self.btn_start = tk.Button(
            ctl_bar,
            text="▶  BẮT ĐẦU AUTO PHỤ BẢN 30025",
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
            padx=16,
            pady=6,
            state="disabled",
            command=self.action_stop_auto,
        )
        self.btn_stop.pack(side="left", padx=4)

        self.btn_lobby = tk.Button(
            ctl_bar,
            text="🚪 Vào Sảnh 30025",
            bg=THEME["bg_sub"],
            fg=THEME["cyan"],
            font=FONT_BODY_BOLD,
            relief="flat",
            padx=10,
            pady=6,
            command=self.action_enter_lobby_manual,
        )
        self.btn_lobby.pack(side="left", padx=4)

        self.btn_reward_npc = tk.Button(
            ctl_bar,
            text="🎁 Nhận Thưởng (NPC 0x01)",
            bg=THEME["bg_sub"],
            fg=THEME["magenta"],
            font=FONT_BODY_BOLD,
            relief="flat",
            padx=10,
            pady=6,
            command=self.action_claim_reward_manual,
        )
        self.btn_reward_npc.pack(side="left", padx=4)

        self.btn_scan_bag = tk.Button(
            ctl_bar,
            text="🎒 Kiểm Tra Túi Đồ",
            bg=THEME["bg_sub"],
            fg=THEME["text_main"],
            font=FONT_BODY,
            relief="flat",
            padx=10,
            pady=6,
            command=self.action_scan_bag,
        )
        self.btn_scan_bag.pack(side="left", padx=4)

        self.btn_clear_log = tk.Button(
            ctl_bar,
            text="🧹 Xóa Log",
            bg=THEME["bg_sub"],
            fg=THEME["text_muted"],
            font=FONT_BODY,
            relief="flat",
            padx=8,
            pady=6,
            command=self.action_clear_log,
        )
        self.btn_clear_log.pack(side="right", padx=4)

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
            height=12,
        )
        self.txt_log.pack(fill="both", expand=True)

        self.txt_log.tag_config("TIME", foreground=THEME["text_muted"])
        self.txt_log.tag_config("INFO", foreground=THEME["text_main"])
        self.txt_log.tag_config("PRIMARY", foreground=THEME["primary"])
        self.txt_log.tag_config("SUCCESS", foreground=THEME["green"])
        self.txt_log.tag_config("WARN", foreground=THEME["yellow"])
        self.txt_log.tag_config("ERROR", foreground=THEME["red"])
        self.txt_log.tag_config("COMBAT", foreground=THEME["orange"])
        self.txt_log.tag_config("STAGE", foreground=THEME["purple"])
        self.txt_log.tag_config("REWARD", foreground=THEME["magenta"])
        self.txt_log.tag_config("WALK", foreground=THEME["cyan"])

        self.log("INFO", "Chào mừng đến với WLO Auto Instance 30025 Manager!")
        self.log("INFO", "Sẵn sàng đính kèm Frida vào client để bắt đầu quy trình 4 Ải + Nhận Thưởng.")

    # --------------------------------------------------------------------------
    # GHI LOG THỜI GIAN THỰC
    # --------------------------------------------------------------------------
    def log(self, tag, message):
        def _append():
            ts = datetime.now().strftime("%H:%M:%S")
            self.txt_log.insert("end", f"[{ts}] ", "TIME")
            tag_name = tag.upper()
            if tag_name not in ["TIME", "INFO", "PRIMARY", "SUCCESS", "WARN", "ERROR", "COMBAT", "STAGE", "REWARD", "WALK"]:
                tag_name = "INFO"
            self.txt_log.insert("end", f"{message}\n", tag_name)
            self.txt_log.see("end")

        if threading.current_thread() is threading.main_thread():
            _append()
        else:
            self.root.after(0, _append)

    def action_clear_log(self):
        self.txt_log.delete("1.0", "end")

    # --------------------------------------------------------------------------
    # QUẢN LÝ TIẾN TRÌNH & ĐÍNH KÈM FRIDA
    # --------------------------------------------------------------------------
    def action_refresh_processes(self):
        if not frida:
            self.log("ERROR", "Thư viện 'frida' chưa được cài đặt (pip install frida).")
            return

        try:
            dev = frida.get_local_device()
            procs = [p for p in dev.enumerate_processes() if "alogin" in p.name.lower()]
            self.combo_procs["values"] = [f"{p.name} (PID: {p.pid})" for p in procs]

            if procs:
                f02_idx = 0
                for idx, p in enumerate(procs):
                    if "f02" in p.name.lower():
                        f02_idx = idx
                        break
                self.combo_procs.current(f02_idx)
                self.log("SUCCESS", f"Đã tìm thấy {len(procs)} cửa sổ game WLO đang hoạt động.")
            else:
                self.combo_procs.set("")
                self.log("WARN", "Không tìm thấy tiến trình alogin-*.exe nào đang chạy.")
        except Exception as e:
            self.log("ERROR", f"Lỗi khi quét tiến trình game: {e}")

    def action_toggle_attach(self):
        if self.frida_session:
            try:
                if self.frida_script:
                    self.frida_script.unload()
                self.frida_session.detach()
            except Exception:
                pass
            self.frida_session = None
            self.frida_script = None
            self.active_socket = -1
            self.btn_attach.config(text="⚡ Kết Nối (Attach)", bg=THEME["primary"])
            self.lbl_status_sock.config(text="● Chưa kết nối", fg=THEME["red"])
            self.log("WARN", f"Đã ngắt kết nối khỏi {self.selected_proc_name}.")
            return

        sel = self.combo_procs.get()
        if not sel:
            messagebox.showwarning("Chưa chọn", "Vui lòng chọn cửa sổ game cần kết nối!")
            return

        try:
            pid = int(sel.split("PID:")[1].replace(")", "").strip())
            name = sel.split("(PID:")[0].strip()
            self.selected_pid = pid
            self.selected_proc_name = name

            dev = frida.get_local_device()
            self.frida_session = dev.attach(pid)
            self.frida_script = self.frida_session.create_script(FRIDA_JS)
            self.frida_script.on("message", self._on_frida_message)
            self.frida_script.load()

            res_sock = self.frida_script.exports_sync.getsocket()
            self.active_socket = res_sock
            if res_sock > 0:
                self.lbl_status_sock.config(text=f"● Socket: #{res_sock} (Port 6414)", fg=THEME["cyan"])
                self.btn_attach.config(text="🔌 Ngắt Kết Nối", bg=THEME["bg_sub"])
                self.log("SUCCESS", f"Đã đính kèm Frida vào {name} (PID: {pid}) - Socket #{res_sock}!")

                if "f02" in name.lower():
                    self.char_id = 0x00002EC8
                    self.lbl_char_info.config(text="Nhân vật: alogin-F02 (0x2EC8)")
                elif "f04" in name.lower():
                    self.char_id = 0x00002ECB
                    self.lbl_char_info.config(text="Nhân vật: alogin-F04 (0x2ECB)")
                else:
                    self.lbl_char_info.config(text=f"Nhân vật: {name}")
            else:
                self.lbl_status_sock.config(text="● Chờ socket gửi/nhận", fg=THEME["yellow"])
                self.btn_attach.config(text="🔌 Ngắt Kết Nối", bg=THEME["bg_sub"])
                self.log("WARN", f"Đã đính kèm {name} nhưng chưa có socket mạng active. Socket sẽ tự nhận khi thao tác.")
        except Exception as e:
            self.log("ERROR", f"Không thể đính kèm Frida vào tiến trình: {e}")

    def _on_frida_message(self, message, data):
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
            if sig == self.last_packet_sig and (now - self.last_packet_time) < 0.05:
                continue
            self.last_packet_sig = sig
            self.last_packet_time = now

            self._process_game_event(direction, opcode, subcode, pdata)

    def _process_game_event(self, direction, opcode, subcode, data):
        if direction != "recv":
            return

        # 1. Trận đánh: Vào trận / Kết thúc
        if opcode == 0x0B:
            if subcode in (0xFA, 0x02):
                with self.enemies_lock:
                    self.alive_enemies.clear()
                self.in_combat = True
                self.waiting_next_turn = False
                self.turn_ready_event.clear()
                self.combat_started_event.set()
                self.combat_ended_event.clear()
                self.log("COMBAT", "⚡ [VÀO TRẬN ĐÁNH] Đã nhận tín hiệu bắt đầu trận đấu (Op: 0x0B)!")
            elif subcode == 0x00:
                with self.enemies_lock:
                    self.alive_enemies.clear()
                self.in_combat = False
                self.waiting_next_turn = False
                self.combat_ended_event.set()
                self.combat_started_event.clear()
                self.turn_ready_event.set()
                self._update_enemies_label()
                self.log("SUCCESS", "🏁 [CHIẾN THẮNG] Trận đánh đã hoàn tất thành công!")

        # 2. Theo dõi vị trí quái còn sống & mở lượt tiếp theo (Op: 0x35 Sub: 0x05 / 0x03)
        elif opcode == 0x35 and self.in_combat and len(data) == 2:
            col, row = data[0], data[1]
            if col in (1, 2) and 1 <= row <= 4:
                pos_hex = f"{col:02x}{row:02x}"
                if subcode == 0x05:
                    with self.enemies_lock:
                        self.alive_enemies.add(pos_hex)
                    if self.waiting_next_turn:
                        self.turn_ready_event.set()
                    self._update_enemies_label()
                elif subcode == 0x03:
                    with self.enemies_lock:
                        self.alive_enemies.discard(pos_hex)
                    self._update_enemies_label()

        # 3. Chuyển cảnh / Nạp Map (Op: 0x16 Sub: 0x04)
        elif opcode == 0x16 and subcode == 0x04:
            self.map_loaded_event.set()
            if self.in_combat:
                self.in_combat = False
                self.combat_ended_event.set()
                self.combat_started_event.clear()
                self.turn_ready_event.set()
                self.log("SUCCESS", "🏁 [RỜI TRẬN] Bản đồ mới nạp -> Kết thúc trận đấu!")
            self.log("STAGE", f"🗺️ [NẠP BẢN ĐỒ] Map Data ({len(data)} bytes) hoàn tất!")

        # 4. Nhận phần thưởng phụ bản (Op: 0x17 Sub: 0x06)
        elif opcode == 0x17 and subcode == 0x06 and len(data) >= 3:
            self.reward_received_event.set()
            code = struct.unpack("<H", data[0:2])[0]
            qty = data[2] if len(data) == 31 else (struct.unpack("<H", data[2:4])[0] if len(data) >= 4 else data[2])
            if code > 0 and qty > 0:
                item_name = get_item_name(code)
                self.log("REWARD", f"🎁 [NHẬN THƯỞNG] {item_name} (0x{code:04X}) x{qty}!")
                if code in self.stats_rewards:
                    self.stats_rewards[code] += qty
                else:
                    self.stats_rewards["other"] += qty
                self._update_stats_ui()

    def send_wlo_packet(self, body_bytes):
        if not self.frida_script:
            self.log("ERROR", "Chưa kết nối Frida! Không thể gửi gói tin.")
            return False

        enc = pack_wlo_packet(body_bytes)
        try:
            res = self.frida_script.exports_sync.sendraw(enc.hex())
            if isinstance(res, dict) and not res.get("success"):
                self.log("WARN", f"Gửi gói tin thất bại: {res.get('error')}")
                return False
            return True
        except Exception as e:
            self.log("ERROR", f"Lỗi gọi Frida sendraw: {e}")
            return False

    def action_scan_bag(self):
        if not self.frida_script:
            messagebox.showwarning("Chưa kết nối", "Vui lòng kết nối Frida trước khi quét túi đồ!")
            return

        try:
            res = self.frida_script.exports_sync.readbag()
            if res.get("success"):
                items = res.get("items", {})
                self.log("PRIMARY", f"🎒 [TÚI ĐỒ] Quét thấy {len(items)} vật phẩm đang có trong túi:")
                for slot in sorted([int(k) for k in items.keys()]):
                    it = items[str(slot)]
                    code = it["code"]
                    qty = it["qty"]
                    name = get_item_name(code)
                    self.log("INFO", f"   • Ô #{slot:02d}: {name} (Mã: 0x{code:04X}) x{qty}")
            else:
                self.log("WARN", "Không tìm thấy mảng túi đồ trong bộ nhớ RAM.")
        except Exception as e:
            self.log("ERROR", f"Lỗi quét túi đồ: {e}")

    # --------------------------------------------------------------------------
    # THAO TÁC THỦ CÔNG & TIỆN ÍCH
    # --------------------------------------------------------------------------
    def action_enter_lobby_manual(self):
        if not self.frida_script:
            messagebox.showwarning("Chưa kết nối", "Vui lòng kết nối Frida trước!")
            return

        def _worker():
            self.log("PRIMARY", f"🚪 Đang mở Sảnh Phụ Bản {DUNGEON_ID} (0x{DUNGEON_ID:04X})...")
            self.send_wlo_packet(bytes.fromhex("5501"))
            time.sleep(0.8)
            self.send_wlo_packet(bytes.fromhex(f"5503{DUNGEON_HEX_LE}"))
            time.sleep(0.8)
            self.send_wlo_packet(bytes.fromhex("5501"))
            time.sleep(0.8)
            self.send_wlo_packet(bytes.fromhex("0202676f"))
            time.sleep(0.8)
            self.send_wlo_packet(bytes.fromhex("550201"))
            self.log("SUCCESS", f"Đã gửi toàn bộ gói tin vào phụ bản {DUNGEON_ID}!")

        threading.Thread(target=_worker, daemon=True).start()

    def action_claim_reward_manual(self):
        if not self.frida_script:
            messagebox.showwarning("Chưa kết nối", "Vui lòng kết nối Frida trước!")
            return

        def _worker():
            self.log("REWARD", "🎁 [NHẬN THƯỞNG] Đang tương tác NPC trả thưởng (14010100)...")
            for pkt_hex, delay in (
                ("14010100", 0.30),
                ("1406", 0.25),
                ("20020e", 0.35),
                ("1406", 0.25),
                ("1406", 0.80),
                ("20020e", 0.25),
                ("0c01", 0.20),
                ("1406", 0.20),
                ("20020e", 0.25),
                ("1736", 0.25),
                ("1736", 0.25),
            ):
                self.send_wlo_packet(bytes.fromhex(pkt_hex))
                time.sleep(delay)
            self.log("SUCCESS", "🎁 Đã gửi chuỗi gói tin nhận thưởng NPC 0x01!")

        threading.Thread(target=_worker, daemon=True).start()

    # --------------------------------------------------------------------------
    # HÀM HỖ TRỢ DI CHUYỂN, CHỜ TRẬN & CHIẾN ĐẤU
    # --------------------------------------------------------------------------
    def _sleep_interruptible(self, seconds):
        step = 0.05
        elapsed = 0.0
        while elapsed < seconds:
            if self.stop_requested or not self.auto_running:
                return False
            time.sleep(min(step, seconds - elapsed))
            elapsed += step
        return True

    def _sleep_move(self, base_seconds=0.54):
        mult = 3.0
        if hasattr(self, "combo_move_speed") and self.combo_move_speed:
            speed_text = self.combo_move_speed.get()
            try:
                mult = float(speed_text.split("x")[0].strip())
            except Exception:
                mult = 3.0
        mult = max(0.5, mult)
        # Ở 3.0x -> 0.18s/bước; 2.0x -> 0.27s/bước; 1.0x -> 0.54s/bước
        adjusted_sec = max(0.18, base_seconds / mult)
        return self._sleep_interruptible(adjusted_sec)

    def _walk_path(self, stage_label, steps, base_delay=0.54, stop_on_combat=True):
        self.log("WALK", f"[{stage_label}] 🚶 Đang di chuyển ({len(steps)} bước)...")
        for pkt_hex in steps:
            if self.stop_requested or not self.auto_running:
                return False
            if stop_on_combat and (self.in_combat or self.combat_started_event.is_set()):
                self.log("COMBAT", f"[{stage_label}] ⚡ Gặp quái trên đường đi, ngắt bước chân vào trận!")
                return True
            if not self.send_wlo_packet(bytes.fromhex(pkt_hex)):
                return False
            if not self._sleep_move(base_delay):
                return False
        # Đợi ngắn sau bước cuối để server xác nhận tọa độ
        return self._sleep_interruptible(0.5)

    def _wait_for_combat_start(self, stage_name, timeout=14.0, retry_func=None):
        self.log("INFO", f"[{stage_name}] ⏳ Đang chờ tín hiệu vào trận (Op: 0x0B)...")
        start_wait = time.time()
        last_retry = start_wait

        while (time.time() - start_wait) < timeout:
            if self.stop_requested or not self.auto_running:
                return False

            if self.in_combat or self.combat_started_event.is_set():
                self.in_combat = True
                self.combat_ended_event.clear()
                self.log("SUCCESS", f"[{stage_name}] ⚡ Đã vào trận! Chuẩn bị ra chiêu...")
                return True

            now = time.time()
            if retry_func and (now - last_retry) >= 2.8:
                self.log("WARN", f"[{stage_name}] Chưa vào trận sau {now - start_wait:.1f}s, gửi lại lệnh kích hoạt...")
                try:
                    retry_func()
                except Exception as e:
                    self.log("ERROR", f"Lỗi gửi lại kích hoạt: {e}")
                last_retry = now

            time.sleep(0.08)

        if self.in_combat or self.combat_started_event.is_set():
            self.in_combat = True
            self.combat_ended_event.clear()
            return True

        self.log("ERROR", f"[{stage_name}] ❌ Quá thời gian ({timeout}s) không nhận được tín hiệu vào trận!")
        return False

    def _choose_combat_targets(self, char_skill, pet_skill, turn):
        """
        Chọn mục tiêu thông minh từ danh sách quái còn sống (Op 0x35 Sub 0x05):
        - Nếu kỹ năng là 75ea (Phòng thủ): nhắm vào chính mình (Pet -> 0402, Char -> 0302).
        - Nếu tấn công: Pet ưu tiên Hàng 2 (0102/0202), Char ưu tiên Hàng 3 (0203/0103)
          và cố gắng chọn khác mục tiêu với Pet khi có >= 2 quái còn sống để quét nhanh hơn.
        """
        with self.enemies_lock:
            alive = set(self.alive_enemies)

        # Fallback tuần hoàn nếu chưa nhận được danh sách Op 0x35
        fallback_pet = PET_TARGET_PRIORITY[(turn - 1) % 4]
        fallback_char = CHAR_TARGET_PRIORITY[(turn - 1) % 4]

        if pet_skill == "75ea":
            pet_target = "0402"
        elif alive:
            pet_target = next((p for p in PET_TARGET_PRIORITY if p in alive), sorted(alive)[0])
        else:
            pet_target = fallback_pet

        if char_skill == "75ea":
            char_target = "0302"
        elif alive:
            # Ưu tiên mục tiêu khác Pet (hoặc khác hàng) nếu có nhiều hơn 1 quái
            pet_row = pet_target[2:4] if pet_skill != "75ea" else ""
            diff_row_candidates = [p for p in CHAR_TARGET_PRIORITY if p in alive and p[2:4] != pet_row]
            if diff_row_candidates:
                char_target = diff_row_candidates[0]
            else:
                char_target = next((p for p in CHAR_TARGET_PRIORITY if p in alive), sorted(alive)[0])
        else:
            char_target = fallback_char

        return pet_target, char_target

    def _execute_combat_loop(self, card_idx, stage_name, char_skill, pet_skill, max_turns=80):
        # Đợi ngắn 0.35s để gom đủ gói Op:0x35 Sub:0x05 vị trí quái ban đầu
        if not self._sleep_interruptible(0.35):
            return False

        turn = 1
        while self.in_combat and not self.combat_ended_event.is_set():
            if self.stop_requested or not self.auto_running:
                return False

            if turn > max_turns:
                self.log("WARN", f"[{stage_name}] ⚠️ Đã vượt giới hạn an toàn {max_turns} hiệp!")
                break

            pet_target, char_target = self._choose_combat_targets(char_skill, pet_skill, turn)

            self._update_card_badge(card_idx, f"Hiệp {turn}...", THEME["orange"])
            self.log(
                "COMBAT",
                f"[{stage_name}] ⚔️ Hiệp {turn}: Pet ({pet_skill}) -> {pet_target} | Char ({char_skill}) -> {char_target}",
            )

            self.turn_ready_event.clear()
            self.waiting_next_turn = False

            pkt_pet = bytes.fromhex(f"32010402{pet_target}{pet_skill}000000")
            pkt_char = bytes.fromhex(f"32010302{char_target}{char_skill}000000")

            self.send_wlo_packet(pkt_pet)
            if not self._sleep_interruptible(0.20):
                return False
            self.send_wlo_packet(pkt_char)

            # Chờ hoạt ảnh hiệp kết thúc hoặc server mở lượt mới (Op 0x35 Sub 0x05)
            self.waiting_next_turn = True
            waited = 0.0
            max_turn_wait = 10.5
            while waited < max_turn_wait:
                if not self._sleep_interruptible(0.1):
                    return False
                waited += 0.1
                if not self.in_combat or self.combat_ended_event.is_set():
                    break
                if waited >= 1.5 and self.turn_ready_event.is_set():
                    self._sleep_interruptible(0.3)
                    break

            self.waiting_next_turn = False
            turn += 1

        self.combat_ended_event.wait(timeout=1.0)
        return True

    # --------------------------------------------------------------------------
    # TIẾN TRÌNH AUTO CHÍNH
    # --------------------------------------------------------------------------
    def action_start_auto(self):
        if not self.frida_script:
            messagebox.showwarning("Chưa kết nối", "Vui lòng kết nối Frida tới game trước!")
            return

        if self.auto_running:
            return

        try:
            total_loops = int(self.spin_loops.get().strip())
        except ValueError:
            total_loops = 1

        self.stats_total_rounds = total_loops
        self.stats_rounds_completed = 0
        self.stats_start_time = time.time()
        self.auto_running = True
        self.stop_requested = False

        self.btn_start.config(state="disabled")
        self.btn_stop.config(state="normal")
        self._reset_stage_badges()

        self.auto_thread = threading.Thread(target=self._run_auto_loop, daemon=True)
        self.auto_thread.start()

    def action_stop_auto(self):
        if not self.auto_running:
            return
        self.stop_requested = True
        self.log("WARN", "⚠️ Đã nhận lệnh dừng lại! Đang ngắt tiến trình tự động...")
        self.btn_stop.config(state="disabled")

    def _run_auto_loop(self):
        total = self.stats_total_rounds
        self.log("PRIMARY", f"🚀 KHỞI ĐỘNG TIẾN TRÌNH AUTO PHỤ BẢN {DUNGEON_ID} ({total} VÒNG)")

        for current_round in range(1, total + 1):
            if self.stop_requested:
                break

            self.stats_round_start = time.time()
            self._update_round_label(current_round, total)
            self._reset_stage_badges()
            self.log("STAGE", "\n=======================================================")
            self.log("STAGE", f"▶ BẮT ĐẦU VÒNG {current_round}/{total} - PHỤ BẢN {DUNGEON_ID}")
            self.log("STAGE", "=======================================================")

            char_skill_hex = self.entry_char_skill.get().strip().lower() or "1f3b"
            pet_skill_hex = self.entry_pet_skill.get().strip().lower() or "043b"

            # GIAI ĐOẠN 0: VÀO SẢNH & NẠP PHỤ BẢN 30025
            self.log("INFO", f"[BƯỚC 0] Mở sảnh phụ bản {DUNGEON_ID} (0x{DUNGEON_ID:04X})...")
            self.map_loaded_event.clear()
            self.send_wlo_packet(bytes.fromhex("5501"))
            if not self._sleep_interruptible(0.8):
                break
            self.send_wlo_packet(bytes.fromhex(f"5503{DUNGEON_HEX_LE}"))
            if not self._sleep_interruptible(0.8):
                break
            self.send_wlo_packet(bytes.fromhex("5501"))
            if not self._sleep_interruptible(0.8):
                break
            self.send_wlo_packet(bytes.fromhex("0202676f"))
            if not self._sleep_interruptible(0.8):
                break
            self.send_wlo_packet(bytes.fromhex("550201"))

            self.log("INFO", "[BƯỚC 0] Đang chờ nạp bản đồ phụ bản (Op: 0x16 Sub: 0x04)...")
            self.map_loaded_event.wait(timeout=4.5)
            if not self._sleep_interruptible(0.8):
                break

            # Hộp thoại mở đầu phụ bản 30025 (Option 14 / 0x0E)
            for pkt_hex, wait_s in (
                ("0c01", 0.20),
                ("1406", 0.20),
                ("1406", 0.20),
                ("20020e", 0.35),
                ("1736", 0.30),
                ("2003", 0.60),
            ):
                self.send_wlo_packet(bytes.fromhex(pkt_hex))
                if not self._sleep_interruptible(wait_s):
                    break
            if self.stop_requested:
                break

            # CHẠY LIÊN TIẾP 4 ẢI
            all_stages_ok = True
            for idx, stage_cfg in enumerate(STAGES_CONFIG):
                if not self._execute_stage(idx, stage_cfg, char_skill_hex, pet_skill_hex):
                    all_stages_ok = False
                    break

            if not all_stages_ok:
                break

            # QUAY VỀ NPC 0x01 NHẬN THƯỞNG & THOÁT PHỤ BẢN
            if not self._execute_reward_and_exit():
                break

            # HOÀN TẤT VÒNG & HỒI PHỤC HP/SP
            self.stats_rounds_completed += 1
            round_elapsed = time.time() - self.stats_round_start
            self.log("SUCCESS", f"✨ HOÀN TẤT VÒNG {current_round}/{total} TRONG {round_elapsed:.1f} GIÂY!")
            self._update_stats_ui()

            if self.var_auto_heal.get():
                self._execute_auto_heal()

            if current_round < total and not self.stop_requested:
                self.log("INFO", "Nghỉ 2.5 giây trước khi vào vòng tiếp theo...")
                if not self._sleep_interruptible(2.5):
                    break

        self._on_auto_finished()

    def _execute_stage(self, card_idx, cfg, char_skill, pet_skill):
        stage_name = f"ẢI {cfg['num']}"
        self._update_card_badge(card_idx, "Đang đi...", THEME["yellow"])

        self.in_combat = False
        self.combat_started_event.clear()
        self.combat_ended_event.clear()

        # 1. Di chuyển tới vị trí NPC ải
        if not self._walk_path(stage_name, cfg["walk"], base_delay=0.54, stop_on_combat=True):
            return False

        # 2. Nếu chưa tự vào trận trên đường đi -> Kích hoạt đối thoại NPC
        if not self.in_combat and not self.combat_started_event.is_set():
            self._update_card_badge(card_idx, "Đối thoại...", THEME["primary"])

            def _trigger_stage():
                for pkt_hex, wait_s in cfg["trigger"]:
                    if self.stop_requested or not self.auto_running:
                        return
                    if self.in_combat or self.combat_started_event.is_set():
                        return
                    self.send_wlo_packet(bytes.fromhex(pkt_hex))
                    time.sleep(wait_s)

            def _retry_stage():
                # Nhắc lại 2 bước cuối phòng trường hợp mạng lag chưa đứng sát NPC
                for tail_walk in cfg["walk"][-2:]:
                    if self.in_combat or self.combat_started_event.is_set():
                        return
                    self.send_wlo_packet(bytes.fromhex(tail_walk))
                    time.sleep(0.25)
                _trigger_stage()

            _trigger_stage()

            self._update_card_badge(card_idx, "Chờ vào trận...", THEME["yellow"])
            if not self._wait_for_combat_start(stage_name, timeout=15.0, retry_func=_retry_stage):
                self._update_card_badge(card_idx, "Lỗi vào trận", THEME["red"])
                return False

        # 3. Chiến đấu tự động đến khi kết thúc
        if not self._execute_combat_loop(card_idx, stage_name, char_skill, pet_skill):
            return False

        # 4. Đóng hộp thoại sau trận theo đúng chuỗi capture
        for pkt_hex in cfg.get("post_packets", ["1406", "1406", "1406", "2003"]):
            self.send_wlo_packet(bytes.fromhex(pkt_hex))
            if not self._sleep_interruptible(0.28):
                return False
        if not self._sleep_interruptible(0.4):
            return False

        if cfg["num"] < len(STAGES_CONFIG):
            self._update_card_badge(card_idx, "Hoàn tất ✓", THEME["green"])
        else:
            self._update_card_badge(card_idx, "Hạ Boss ✓", THEME["cyan"])
        return True

    def _execute_reward_and_exit(self):
        last_idx = len(STAGES_CONFIG) - 1
        self._update_card_badge(last_idx, "Đi nhận quà...", THEME["magenta"])
        self.log("WALK", "[NHẬN THƯỞNG] Đang quay về NPC trả thưởng 0x01 tại (4182, 1875)...")

        if not self._walk_path("NHẬN THƯỞNG", REWARD_WALK_PATH, base_delay=0.54, stop_on_combat=False):
            return False

        self._update_card_badge(last_idx, "Nhận thưởng...", THEME["magenta"])
        self.log("REWARD", "🎁 [NPC 0x01] Đang tương tác NPC trả thưởng (14010100 -> Opt 14)...")
        self.reward_received_event.clear()
        self.map_loaded_event.clear()

        for attempt in range(1, 4):
            if self.stop_requested or not self.auto_running:
                return False
            self.send_wlo_packet(bytes.fromhex("14010100"))
            if not self._sleep_interruptible(0.30):
                return False
            self.send_wlo_packet(bytes.fromhex("1406"))
            if not self._sleep_interruptible(0.25):
                return False
            self.send_wlo_packet(bytes.fromhex("20020e"))  # Option 14
            if not self._sleep_interruptible(0.35):
                return False
            self.send_wlo_packet(bytes.fromhex("1406"))
            if not self._sleep_interruptible(0.20):
                return False
            self.send_wlo_packet(bytes.fromhex("1406"))

            if self.reward_received_event.wait(timeout=2.8):
                self.log("SUCCESS", f"🎁 [NPC 0x01] Đã nhận phần thưởng thành công (Lượt {attempt})!")
                break
            else:
                self.log("WARN", f"🎁 [NPC 0x01] Chưa thấy gói quà rơi, thử bấm lại lần {attempt + 1}...")

        # Chờ game tự đưa nhân vật thoát khỏi phụ bản
        self.log("INFO", "🚪 [TỰ ĐỘNG THOÁT] Đang chờ game đưa nhân vật rời khỏi phụ bản...")
        self.map_loaded_event.wait(timeout=4.5)
        if not self._sleep_interruptible(0.8):
            return False

        # Chuỗi đồng bộ cảnh sau khi ra ngoài sảnh map (theo đúng log 30025)
        for pkt_hex, wait_s in (
            ("20020e", 0.20),
            ("0c01", 0.20),
            ("1406", 0.20),
            ("20020e", 0.25),
            ("1736", 0.25),
            ("1736", 1.00),
        ):
            self.send_wlo_packet(bytes.fromhex(pkt_hex))
            if not self._sleep_interruptible(wait_s):
                return False

        self.log("SUCCESS", f"✨ [HOÀN TẤT PHỤ BẢN {DUNGEON_ID}] Đã nhận trọn vẹn phần thưởng và ra ngoài an toàn!")
        self._update_card_badge(last_idx, "Thắng & Nhận Quà ✓", THEME["green"])
        return True

    def _execute_auto_heal(self):
        try:
            slot_num = int(self.spin_heal_slot.get().strip())
            count = int(self.spin_heal_count.get().strip())
            pet_idx = int(self.spin_pet_idx.get().strip())
        except ValueError:
            slot_num, count, pet_idx = 4, 1, 2

        slot_hex = f"{slot_num:02x}"
        pet_hex = f"{pet_idx:02x}"
        self.log("PRIMARY", f"💊 [HỒI PHỤC] Cắn thuốc Ô #{slot_num:02d} ({count} lần) cho Char & Pet #{pet_idx}...")

        for _ in range(count):
            if self.stop_requested:
                break
            self.send_wlo_packet(bytes.fromhex(f"170f{slot_hex}010000"))
            self._sleep_interruptible(0.35)
            self.send_wlo_packet(bytes.fromhex(f"170f{slot_hex}01{pet_hex}00"))
            self._sleep_interruptible(0.35)

    # --------------------------------------------------------------------------
    # CẬP NHẬT GIAO DIỆN & TRẠNG THÁI
    # --------------------------------------------------------------------------
    def _update_card_badge(self, index, text, color):
        def _update():
            if 0 <= index < len(self.stage_cards):
                self.stage_cards[index]["badge"].config(text=text, fg=color)

        self.root.after(0, _update)

    def _reset_stage_badges(self):
        def _reset():
            for card in self.stage_cards:
                card["badge"].config(text="Chờ...", fg=THEME["text_muted"])

        self.root.after(0, _reset)

    def _update_round_label(self, current, total):
        def _update():
            self.lbl_stat_rounds.config(text=f"Tiến độ: Vòng {current} / {total}")

        self.root.after(0, _update)

    def _update_enemies_label(self):
        with self.enemies_lock:
            alive_list = sorted(self.alive_enemies)
        txt = f"Quái còn sống ({len(alive_list)}): {', '.join(alive_list)}" if alive_list else "Quái còn sống: --"

        def _update():
            self.lbl_stat_enemies.config(text=txt)

        self.root.after(0, _update)

    def _update_stats_ui(self):
        def _update():
            elapsed = time.time() - self.stats_start_time if self.stats_start_time else 0
            mins = int(elapsed // 60)
            secs = int(elapsed % 60)
            avg = (elapsed / self.stats_rounds_completed) if self.stats_rounds_completed > 0 else 0
            avg_m = int(avg // 60)
            avg_s = int(avg % 60)

            self.lbl_stat_time.config(text=f"Thời gian: {mins:02d}:{secs:02d} (TB: {avg_m:02d}:{avg_s:02d}/vòng)")
            self.lbl_stat_cc54.config(text=f"🎁 Vật phẩm 0xCC54: {self.stats_rewards.get(0xCC54, 0)}")
            self.lbl_stat_cap3.config(text=f"💊 Capsule3 (0x8526): {self.stats_rewards.get(0x8526, 0)}")
            self.lbl_stat_egg.config(text=f"🥚 MagicalEgg (0x855E): {self.stats_rewards.get(0x855E, 0)}")
            self.lbl_stat_other.config(text=f"📦 Đạo cụ khác: {self.stats_rewards.get('other', 0)}")

        self.root.after(0, _update)

    def _on_auto_finished(self):
        def _finish():
            self.auto_running = False
            self.btn_start.config(state="normal")
            self.btn_stop.config(state="disabled")
            self.log(
                "PRIMARY",
                f"🏁 Phiên Auto Phụ Bản {DUNGEON_ID} đã dừng lại. Tổng cộng hoàn tất: {self.stats_rounds_completed} vòng.",
            )

        self.root.after(0, _finish)


# ==============================================================================
# HÀM KHỞI CHẠY CHÍNH (ENTRY POINT)
# ==============================================================================
def main():
    root = tk.Tk()
    app = WLODungeon30025App(root)

    def on_closing():
        if app.auto_running:
            if messagebox.askyesno("Đang chạy", "Tiến trình Auto đang hoạt động. Bạn có chắc muốn dừng và thoát?"):
                app.action_stop_auto()
                root.destroy()
        else:
            root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_closing)
    root.mainloop()


if __name__ == "__main__":
    main()
