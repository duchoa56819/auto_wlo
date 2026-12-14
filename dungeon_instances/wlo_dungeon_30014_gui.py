#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WLO AUTO INSTANCE 30014 - QUẢN LÝ PHỤ BẢN 30014 TỰ ĐỘNG
======================================================
Ứng dụng đồ họa tự động hóa 100% quy trình đi Phụ Bản ID 30014 (0x753E),
xây dựng dựa trên kiến trúc wlo_dungeon_30009_gui.py và log thực tế f02_instance_capture.log:

1. Tự động nhận diện và kết nối Frida Hook tới cửa sổ game (alogin-*.exe).
2. Tự động vào Sảnh Phụ Bản (Lobby), chọn Phụ bản 30014 (0x753E), bấm 'go' và bắt đầu.
3. Vượt qua liên tiếp 8 Ải chiến đấu:
   - Ải 1 (Lính gác Đông):     Đi tới (4742, 1255) -> NPC 0x0E -> Menu 13 (0x0D) -> 1 hiệp.
   - Ải 2 (Phục kích Đông Bắc): Đi tới (3382, 575)  -> Trigger 0x07 -> Menu 10 (0x0A) -> 1 hiệp.
   - Ải 3 (Thủ lĩnh Bắc):      Đi tới (3142, 475)  -> NPC 0x0C -> Menu 9 (0x09) -> 2 hiệp.
   - Ải 4 (Lính gác Nam):      Đi tới (2622, 2175) -> NPC 0x0D -> Menu 13 (0x0D) -> 1 hiệp.
   - Ải 5 (Phục kích Tây Nam): Đi tới (1342, 1555) -> Trigger 0x03 -> Menu 15 (0x0F) -> 1 hiệp.
   - Ải 6 (Thủ lĩnh Tây):      Đi tới (1202, 1495) -> NPC 0x0B -> Menu 9 (0x09) -> 2 hiệp.
   - Ải 7 (Phục kích Trung tâm): Đi tới (2642, 1275) -> Trigger 0x05 -> Menu 14 (0x0E) -> 1 hiệp.
   - Ải 8 (Boss Cuối):         Đi tới (1862, 875)  -> NPC 0x0A -> Menu 9 (0x09) -> 2 hiệp.
4. Di chuyển tới NPC trả thưởng (4162, 1775) -> NPC 0x15 -> Menu 14 (0x0E) -> Nhận thưởng:
   - 0xCBFA (x5), Capsule3 (0x8526 x1), MagicalEgg (0x855E x2).
5. Tự động cắn thuốc hồi phục HP/SP cho Nhân vật và Pet sau mỗi vòng.
6. Hỗ trợ tách mục tiêu Pet/Char trong cùng 1 hiệp + theo dõi quái còn sống (Op 0x35) để fallback thông minh.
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
DUNGEON_ID = 30014
DUNGEON_HEX_LE = "3e7500"  # 30014 = 0x753E -> Little-Endian 3e 75 00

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

# Tự động tìm wlo_items_database.json ở thư mục hiện tại, inventory_management hoặc thư mục game gốc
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
    0xCBFA: "🎁 Phần Thưởng 30014 (0xCBFA)",
    0x8526: "💊 Viên Nhộng 3 (Capsule3)",
    0x855E: "🥚 Trứng Phép Thuật (MagicalEgg)",
}


def get_item_name(code_int):
    code_hex = f"0x{code_int:04X}"
    if code_hex in ITEM_DB and ITEM_DB[code_hex].get("name"):
        return ITEM_DB[code_hex]["name"]
    if code_int in KNOWN_REWARDS:
        return KNOWN_REWARDS[code_int]
    return code_hex


# ==============================================================================
# DỮ LIỆU LỘ TRÌNH 8 ẢI + NPC TRẢ THƯỞNG (TRÍCH XUẤT TỪ f02_instance_capture.log)
# ==============================================================================
STAGES_CONFIG = [
    {
        "num": 1,
        "name": "Ải 1: Lính Gác Đông",
        "pos": "(4742, 1255)",
        "opt": "NPC 0E | Opt 13",
        "rounds": "1 hiệp",
        "walk": [
            ("060102760e2b07ccd7", 0.98),
            ("060101fe0dc706cccf", 1.42),
            ("060101220d4f06ccee", 1.62),
            ("0601015a0ceb05ccc8", 1.43),
            ("0601006e0c3705ccf0", 1.32),
            ("060100aa0cab04ccc9", 1.50),
            ("060107720d5b04cce7", 1.41),
            ("060107fe0d0b04ccc8", 0.52),
            ("0601074e0ee303ccf6", 0.75),
            ("060107b20ebb03cce8", 0.45),
            ("060107da0e7f03ccfa", 0.72),
            ("0601073e0f5703ccf8", 0.71),
            ("060106de0f5703ccca", 0.68),
            ("0601065610a703cccb", 0.64),
            ("060105ba10f703cce9", 0.72),
            ("06010632111f04ccfc", 0.70),
            ("06010596115b04cce6", 0.78),
            ("0601060e128304cce4", 0.80),
            ("0601052212d304ccf9", 1.20),
            ("0601068612e704ccfc", 0.90),
        ],
        "trigger": [
            ("14010e00", 0.25),
            ("20020d", 0.35),
            ("1406", 0.25),
            ("20020d", 0.35),
            ("1406", 0.25),
            ("1406", 0.20),
        ],
        "plans": [
            {
                "pet_target": "0102",
                "char_target": "0203",
                "pet_tail": "377000",
                "char_tail": "4c2c00",
                "desc": "Pet 0102 (H2C1) | Char 0203 (H3C2)",
            },
        ],
        "post_1406": 3,
    },
    {
        "num": 2,
        "name": "Ải 2: Phục Kích Đ.Bắc",
        "pos": "(3382, 575)",
        "opt": "Trig 07 | Opt 10",
        "rounds": "1 hiệp",
        "walk": [
            ("06010182114704ccdb", 0.47),
            ("0601001e110b04cce3", 0.51),
            ("060101ce10f703cce3", 0.64),
            ("0601017e10cf03ccc8", 0.63),
            ("0601011a10a703cce4", 0.62),
            ("060101ca0f7f03ccfe", 0.63),
            ("0601017a0f5703ccd3", 0.72),
            ("0601012a0f2f03cced", 0.63),
            ("060101c60e0703cce4", 0.72),
            ("060101620ecb02cccf", 0.70),
            ("060101fe0da302ccd9", 0.90),
            ("0601019a0d6702ccfd", 0.71),
            ("060102360d3f02ccea", 0.85),
        ],
        "trigger": [
            ("14080700", 0.25),
            ("06020a8c0d6202cceb", 0.25),
            ("20020a", 0.35),
            ("1406", 0.25),
            ("1406", 0.20),
        ],
        "plans": [
            {
                "pet_target": "0202",
                "char_target": "0103",
                "pet_tail": "abd400",
                "char_tail": "941a00",
                "desc": "Pet 0202 (H2C2) | Char 0103 (H3C1)",
            },
        ],
        "post_1406": 4,
    },
    {
        "num": 3,
        "name": "Ải 3: Thủ Lĩnh Bắc",
        "pos": "(3142, 475)",
        "opt": "NPC 0C | Opt 9",
        "rounds": "2 hiệp",
        "walk": [
            ("060101d20c1702ccf1", 0.80),
            ("060101460cdb01cccd", 0.90),
        ],
        "trigger": [
            ("14010c00", 0.25),
            ("200209", 0.35),
            ("1406", 0.25),
            ("200209", 0.35),
            ("1406", 0.25),
            ("1406", 0.20),
        ],
        "plans": [
            {
                "pet_target": "0102",
                "char_target": "0203",
                "pet_tail": "cd4000",
                "char_tail": "051a00",
                "desc": "Pet 0102 (H2C1) | Char 0203 (H3C2)",
            },
            {
                "pet_target": "0201",
                "char_target": "0201",
                "pet_tail": "838d00",
                "char_tail": "103100",
                "desc": "Dứt điểm 0201 (H1C2)",
            },
        ],
        "post_1406": 3,
    },
    {
        "num": 4,
        "name": "Ải 4: Lính Gác Nam",
        "pos": "(2622, 2175)",
        "opt": "NPC 0D | Opt 13",
        "rounds": "1 hiệp",
        "walk": [
            ("060105fa0c6702ccd3", 0.90),
            ("060105260edf02ccef", 0.64),
            ("0601058a0e1b03cccc", 0.71),
            ("060105c60e5703ccfd", 1.02),
            ("060105da0e9303cce5", 0.37),
            ("0601048a0ee303cce7", 0.30),
            ("060103ea0d1f04ccde", 0.45),
            ("060103ae0d5b04ccee", 0.41),
            ("060103360d8304ccef", 0.42),
            ("060103d20cab04cced", 0.55),
            ("060103820cd304ccf7", 0.55),
            ("060102460ce704ccda", 0.62),
            ("060103f60b2305ccfb", 0.60),
            ("060103a60b4b05cce9", 0.86),
            ("0601037e0b7305cced", 0.64),
            ("0601031a0baf05ccd9", 0.50),
            ("060103a20ac305ccfc", 0.43),
            ("060103520ad705ccd2", 0.50),
            ("060103020aff05ccee", 0.70),
            ("0601029e092706cce3", 0.62),
            ("06010362096306ccfc", 0.48),
            ("060103ea088b06ccfe", 0.63),
            ("0601039a08b306ccc9", 0.57),
            ("0601034a08db06ccca", 0.57),
            ("06010322080307cce6", 0.48),
            ("06010322081707cce1", 0.48),
            ("06010336085307ccde", 0.69),
            ("0601044a088f07ccf8", 0.43),
            ("060105d608df07ccfc", 0.38),
            ("0601053a090708cccd", 0.39),
            ("0601059e091b08cce9", 0.51),
            ("060106020a4308ccd5", 0.75),
            ("0601053e0a7f08ccff", 0.90),
        ],
        "trigger": [
            ("14010d00", 0.25),
            ("20020d", 0.35),
            ("1406", 0.25),
            ("20020d", 0.35),
            ("1406", 0.25),
            ("1406", 0.20),
        ],
        "plans": [
            {
                "pet_target": "0102",
                "char_target": "0203",
                "pet_tail": "235700",
                "char_tail": "83cd00",
                "desc": "Pet 0102 (H2C1) | Char 0203 (H3C2)",
            },
        ],
        "post_1406": 3,
    },
    {
        "num": 5,
        "name": "Ải 5: Phục Kích T.Nam",
        "pos": "(1342, 1555)",
        "opt": "Trig 03 | Opt 15",
        "rounds": "1 hiệp",
        "walk": [
            ("0601014e09f307ccce", 0.45),
            ("060101fe08cb07ccd9", 0.67),
            ("0601019a08a307ccd2", 0.48),
            ("0601014a087b07ccdc", 0.53),
            ("060101fa075307ccda", 0.57),
            ("06010196071707cce5", 0.60),
            ("06010146071707ccec", 0.60),
            ("0601010a070307ccfe", 0.67),
            ("0601019206c706cce7", 0.50),
            ("0601016a069f06ccf2", 0.60),
            ("0601011a067706ccda", 0.75),
            ("060101ca056306ccd5", 0.90),
            ("0601013e051306ccc9", 0.80),
        ],
        "trigger": [
            ("14080300", 0.25),
            ("06020fa2054d06cccd", 0.25),
            ("20020f", 0.35),
            ("1406", 0.25),
            ("1406", 0.20),
        ],
        "plans": [
            {
                "pet_target": "0202",
                "char_target": "0104",
                "pet_tail": "80e800",
                "char_tail": "305b00",
                "desc": "Pet 0202 (H2C2) | Char 0104 (H4C1)",
            },
        ],
        "post_1406": 4,
    },
    {
        "num": 6,
        "name": "Ải 6: Thủ Lĩnh Tây",
        "pos": "(1202, 1495)",
        "opt": "NPC 0B | Opt 9",
        "rounds": "2 hiệp",
        "walk": [
            ("06010152052706ccdc", 0.80),
            ("060101b204d705ccf6", 0.90),
        ],
        "trigger": [
            ("14010b00", 0.25),
            ("200209", 0.35),
            ("1406", 0.25),
            ("200209", 0.35),
            ("1406", 0.25),
            ("1406", 0.20),
        ],
        "plans": [
            {
                "pet_target": "0102",
                "char_target": "0203",
                "pet_tail": "7f7000",
                "char_tail": "5fd500",
                "desc": "Pet 0102 (H2C1) | Char 0203 (H3C2)",
            },
            {
                "pet_target": "0201",
                "char_target": "0201",
                "pet_tail": "606d00",
                "char_tail": "809f00",
                "desc": "Dứt điểm 0201 (H1C2)",
            },
        ],
        "post_1406": 3,
    },
    {
        "num": 7,
        "name": "Ải 7: Phục Kích Giữa",
        "pos": "(2642, 1275)",
        "opt": "Trig 05 | Opt 14",
        "rounds": "1 hiệp",
        "walk": [
            ("060105a2056306ccde", 0.80),
            ("0601059206db06ccd4", 0.52),
            ("060105ce060307ccd3", 0.30),
            ("060105f6060307ccdf", 0.30),
            ("0601050a070307ccfe", 0.95),
            ("06010596073f07ccde", 0.30),
            ("060100e6070307cce1", 0.30),
            ("0601060e082b07ccd6", 0.34),
            ("0601074a08ef06cced", 0.63),
            ("0601078608c706ccca", 0.32),
            ("0601079a08c706cce7", 0.43),
            ("060107ae08b306cce2", 0.38),
            ("060107d6089f06cccd", 0.52),
            ("06010712097706ccf7", 0.47),
            ("0601004e094f06cce9", 0.48),
            ("060107b2093b06ccd0", 0.48),
            ("060107ee091306ccfb", 0.49),
            ("0601073e0aeb05cce8", 0.80),
            ("060107660aaf05cccb", 0.60),
            ("060100660a4b05cceb", 0.66),
            ("060100520afb04cce7", 0.80),
        ],
        "trigger": [
            ("14080500", 0.25),
            ("06020e540a0c05ccd9", 0.25),
            ("20020e", 0.35),
            ("1406", 0.25),
            ("1406", 0.20),
        ],
        "plans": [
            {
                "pet_target": "0202",
                "char_target": "0203",
                "pet_tail": "be9500",
                "char_tail": "475800",
                "desc": "Pet 0202 (H2C2) | Char 0203 (H3C2)",
            },
        ],
        "post_1406": 4,
    },
    {
        "num": 8,
        "name": "Ải 8: BOSS & Thưởng",
        "pos": "(1862, 875)",
        "opt": "NPC 0A | Opt 9",
        "rounds": "2 hiệp + Quà",
        "walk": [
            ("06010176099704ccc8", 0.80),
            ("060101ae080b04ccd8", 0.35),
            ("0601017208f703ccd7", 0.35),
            ("0601014a08e303ccec", 0.30),
            ("0601013608e303ccf4", 0.52),
            ("0601012208e303ccd6", 0.43),
            ("060101e607bb03ccdb", 0.45),
            ("060101aa07a703ccfc", 0.45),
            ("0601016e079303cce5", 0.51),
            ("06010146076b03ccca", 0.90),
        ],
        "trigger": [
            ("14010a00", 0.25),
            ("200209", 0.35),
            ("1406", 0.25),
            ("200209", 0.35),
            ("1406", 0.25),
            ("200209", 0.35),
            ("1406", 0.25),
            ("1406", 0.20),
        ],
        "plans": [
            {
                "pet_target": "0202",
                "char_target": "0203",
                "pet_tail": "cb6100",
                "char_tail": "990000",
                "desc": "Boss H1: Pet 0202 | Char 0203",
            },
            {
                "pet_target": "0204",
                "char_target": "0204",
                "pet_tail": "bc1200",
                "char_tail": "04fe00",
                "desc": "Boss H2: Dứt điểm 0204 (H4C2)",
            },
        ],
        "post_1406": 3,
    },
]

REWARD_WALK_PATH = [
    ("0601054a08bb03cce0", 0.95),
    ("060105fe081f04ccf4", 1.02),
    ("0601054e096f04ccd7", 1.03),
    ("060105da09bf04ccd4", 0.90),
    ("060105660afb04ccfb", 0.90),
    ("060105b60a4b05cced", 0.60),
    ("0601056a0b8705cce9", 0.60),
    ("060106ce0b9b05ccee", 0.54),
    ("060105320cc305ccf9", 0.70),
    ("060106960ceb05ccec", 0.63),
    ("060105fa0c4f06cccf", 0.62),
    ("0601055e0d7706cce8", 0.66),
    ("060106c20d9f06ccf5", 0.54),
    ("060105120edb06ccf4", 0.48),
    ("0601054e0e0307cce1", 0.72),
    ("060105b20e3f07cce9", 0.63),
    ("060105020f6707cce4", 0.71),
    ("060106520f5307ccdf", 0.34),
    ("060106f20f5307ccde", 0.57),
    ("0601061a102b07ccf2", 0.75),
    ("0601062e101707ccc9", 0.58),
    ("0601074210ef06cce0", 0.85),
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
class WLODungeon30014App:
    def __init__(self, root):
        self.root = root
        self.root.title("WLO AUTO INSTANCE 30014 - QUẢN LÝ PHỤ BẢN TỰ ĐỘNG")
        self.root.geometry("1060x880")
        self.root.minsize(960, 760)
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
            0xCBFA: 0,  # Phần thưởng chính 30014 (x5)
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
            text="⚡ WLO AUTO PHỤ BẢN 30014 (0x753E) - QUẢN LÝ TỰ ĐỘNG",
            font=FONT_TITLE,
            fg=THEME["primary"],
            bg=THEME["bg_dark"],
        )
        lbl_title.pack(side="left")

        lbl_sub = tk.Label(
            header_frame,
            text="Engine Frida | Lộ trình 8 Ải + Nhận Thưởng Tự Động",
            font=FONT_BODY,
            fg=THEME["text_muted"],
            bg=THEME["bg_dark"],
        )
        lbl_sub.pack(side="right", padx=5)

        # 2. KHUNG CHỌN TIẾN TRÌNH & TRẠNG THÁI (PROCESS SELECTION)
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

        # 3. BẢNG THEO DÕI 8 ẢI CHIẾN ĐẤU (2 HÀNG x 4 CỘT)
        stages_box = tk.LabelFrame(
            self.root,
            text="  🗺️ TIẾN ĐỘ 8 ẢI PHỤ BẢN 30014  ",
            bg=THEME["bg_card"],
            fg=THEME["primary"],
            font=FONT_HEADER,
            padx=8,
            pady=6,
        )
        stages_box.pack(fill="x", padx=12, pady=4)

        self.stage_cards = []
        for i, s in enumerate(STAGES_CONFIG):
            row_idx = i // 4
            col_idx = i % 4
            card = tk.Frame(stages_box, bg=THEME["bg_sub"], relief="ridge", bd=1, padx=6, pady=5)
            card.grid(row=row_idx, column=col_idx, sticky="nsew", padx=4, pady=3)
            stages_box.columnconfigure(col_idx, weight=1)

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
            lbl_subinfo.pack(anchor="w", pady=(1, 3))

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
            cfg_box, text="⚡ Giảm delay giữa các bước đi", bg=THEME["bg_card"], fg=THEME["green"], font=FONT_MONO_SMALL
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
        self.spin_pet_idx.insert(0, "2")  # Khớp log thực tế 170f04010200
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
            cfg_box, text="1F3B (Hỏa Long Kích / Liệt Hỏa)", bg=THEME["bg_card"], fg=THEME["text_muted"], font=FONT_MONO_SMALL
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
            cfg_box, text="043B (Sát thương Pet Hỏa F02/F04)", bg=THEME["bg_card"], fg=THEME["text_muted"], font=FONT_MONO_SMALL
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

        self.lbl_stat_cbfa = tk.Label(
            stat_right, text="🎁 Vật phẩm 0xCBFA: 0", bg=THEME["bg_card"], fg=THEME["green"], font=FONT_BODY_BOLD
        )
        self.lbl_stat_cbfa.pack(anchor="w", pady=1)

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
            text="▶  BẮT ĐẦU AUTO PHỤ BẢN 30014",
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
            text="🚪 Vào Sảnh 30014",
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
            text="🎁 Nhận Thưởng (NPC 0x15)",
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
            height=11,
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

        self.log("INFO", "Chào mừng đến với WLO Auto Instance 30014 Manager!")
        self.log("INFO", "Sẵn sàng đính kèm Frida vào client để bắt đầu quy trình 8 Ải + Nhận Thưởng.")

    # --------------------------------------------------------------------------
    # GHI LOG THỜI GIAN THỰC (THREAD-SAFE LOGGING)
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

        # 2. Theo dõi vị trí quái còn sống & mở hiệp tiếp theo (Op: 0x35 Sub: 0x05 / 0x03)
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
            # Gói thưởng chuẩn WLO dài 31 bytes: [Code 2B LE][Qty 1B][Attributes 28B]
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
            self.log("REWARD", "🎁 [NHẬN THƯỞNG] Đang tương tác NPC trả thưởng (14011500)...")
            self.send_wlo_packet(bytes.fromhex("14011500"))
            time.sleep(0.25)
            self.send_wlo_packet(bytes.fromhex("1406"))
            time.sleep(0.25)
            self.send_wlo_packet(bytes.fromhex("20020e"))
            time.sleep(0.35)
            self.send_wlo_packet(bytes.fromhex("1406"))
            time.sleep(1.0)
            self.send_wlo_packet(bytes.fromhex("0c01"))
            time.sleep(0.2)
            self.send_wlo_packet(bytes.fromhex("1406"))
            time.sleep(0.2)
            self.send_wlo_packet(bytes.fromhex("20020e"))
            time.sleep(0.25)
            self.send_wlo_packet(bytes.fromhex("1736"))
            time.sleep(0.25)
            self.send_wlo_packet(bytes.fromhex("1736"))
            self.log("SUCCESS", "🎁 Đã gửi chuỗi gói tin nhận thưởng NPC 0x15!")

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

    def _sleep_move(self, seconds):
        mult = 3.0
        if hasattr(self, "combo_move_speed") and self.combo_move_speed:
            speed_text = self.combo_move_speed.get()
            try:
                mult = float(speed_text.split("x")[0].strip())
            except Exception:
                mult = 3.0
        mult = max(0.5, mult)
        adjusted_sec = max(0.18, seconds / mult)
        return self._sleep_interruptible(adjusted_sec)

    def _walk_path(self, stage_label, steps):
        total = len(steps)
        self.log("WALK", f"[{stage_label}] 🚶 Đang di chuyển ({total} bước)...")
        for pkt_hex, delay in steps:
            if self.stop_requested or not self.auto_running:
                return False
            if not self.send_wlo_packet(bytes.fromhex(pkt_hex)):
                return False
            if not self._sleep_move(delay):
                return False
        return True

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
            if retry_func and (now - last_retry) >= 2.5:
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

    def _pick_smart_target(self, preferred_target, turn, plan_count):
        """
        Chọn mục tiêu thông minh:
        - Nếu có danh sách quái còn sống (từ Op 0x35 Sub 0x05):
          * Ưu tiên dùng preferred_target nếu vẫn còn sống (hoặc còn trong kế hoạch gốc và chưa mất).
          * Nếu preferred_target đã chết (hoặc vượt quá số hiệp mẫu), tự động chuyển sang quái còn sống đầu tiên.
        - Nếu chưa nhận được Op 0x35: giữ nguyên preferred_target.
        """
        with self.enemies_lock:
            alive = sorted(self.alive_enemies)

        if not alive:
            return preferred_target

        if preferred_target in alive and turn <= plan_count:
            return preferred_target

        if preferred_target in alive:
            return preferred_target

        return alive[0]

    def _execute_combat_loop(self, card_idx, stage_name, round_plans, char_skill, pet_skill, max_turns=60):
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

            plan_idx = min(turn - 1, len(round_plans) - 1)
            plan = round_plans[plan_idx]

            base_pet_target = plan.get("pet_target", plan.get("target", "0102"))
            base_char_target = plan.get("char_target", plan.get("target", "0203"))
            pet_tail = plan.get("pet_tail", "000000")
            char_tail = plan.get("char_tail", "000000")

            pet_target = self._pick_smart_target(base_pet_target, turn, len(round_plans))
            char_target = self._pick_smart_target(base_char_target, turn, len(round_plans))

            self._update_card_badge(card_idx, f"Hiệp {turn}...", THEME["orange"])
            self.log(
                "COMBAT",
                f"[{stage_name}] ⚔️ Hiệp {turn}: Pet ({pet_skill}) -> {pet_target} | Char ({char_skill}) -> {char_target}",
            )

            self.turn_ready_event.clear()
            self.waiting_next_turn = False

            pkt_pet = bytes.fromhex(f"32010402{pet_target}{pet_skill}{pet_tail}")
            pkt_char = bytes.fromhex(f"32010302{char_target}{char_skill}{char_tail}")

            self.send_wlo_packet(pkt_pet)
            if not self._sleep_interruptible(0.20):
                return False
            self.send_wlo_packet(pkt_char)

            # Bắt đầu chờ hoạt ảnh hiệp kết thúc:
            # Thoát sớm ngay khi hết trận (combat_ended_event) hoặc server mở lượt mới (turn_ready_event)
            self.waiting_next_turn = True
            waited = 0.0
            max_turn_wait = 10.5  # Hiệp 1 trong log thực tế mất ~7.5s - 9.5s hoạt ảnh
            while waited < max_turn_wait:
                if not self._sleep_interruptible(0.1):
                    return False
                waited += 0.1
                if not self.in_combat or self.combat_ended_event.is_set():
                    break
                # Chỉ nhận tín hiệu mở lượt mới sau ít nhất 1.5s hoạt ảnh
                if waited >= 1.5 and self.turn_ready_event.is_set():
                    # Chờ thêm 0.3s để nhận đủ danh sách quái còn lại của hiệp mới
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

            # GIAI ĐOẠN 0: VÀO SẢNH & NẠP PHỤ BẢN 30014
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

            # Hộp thoại mở đầu phụ bản 30014 (Option 15 / 0x0F)
            self.send_wlo_packet(bytes.fromhex("0c01"))
            if not self._sleep_interruptible(0.2):
                break
            self.send_wlo_packet(bytes.fromhex("1406"))
            if not self._sleep_interruptible(0.2):
                break
            self.send_wlo_packet(bytes.fromhex("20020f"))  # Option 15
            if not self._sleep_interruptible(0.35):
                break
            self.send_wlo_packet(bytes.fromhex("1736"))
            if not self._sleep_interruptible(0.3):
                break
            self.send_wlo_packet(bytes.fromhex("2003"))  # Đóng thoại
            if not self._sleep_interruptible(0.6):
                break

            # CHẠY LIÊN TIẾP 8 ẢI
            all_stages_ok = True
            for idx, stage_cfg in enumerate(STAGES_CONFIG):
                if not self._execute_stage(idx, stage_cfg, char_skill_hex, pet_skill_hex):
                    all_stages_ok = False
                    break

            if not all_stages_ok:
                break

            # NHẬN THƯỞNG & THOÁT PHỤ BẢN (NPC 0x15 tại 4162, 1775)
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

        # 1. Di chuyển tới vị trí ải
        if not self._walk_path(stage_name, cfg["walk"]):
            return False

        # 2. Kích hoạt NPC / Vùng phục kích
        self._update_card_badge(card_idx, "Kích hoạt...", THEME["primary"])
        self.in_combat = False
        self.combat_started_event.clear()
        self.combat_ended_event.clear()

        def _trigger_stage():
            for pkt_hex, wait_s in cfg["trigger"]:
                if self.stop_requested or not self.auto_running:
                    return
                if self.in_combat or self.combat_started_event.is_set():
                    return
                self.send_wlo_packet(bytes.fromhex(pkt_hex))
                time.sleep(wait_s)

        _trigger_stage()

        # 3. Chờ tín hiệu bắt đầu trận đấu
        self._update_card_badge(card_idx, "Chờ vào trận...", THEME["yellow"])
        if not self._wait_for_combat_start(stage_name, timeout=14.0, retry_func=_trigger_stage):
            self._update_card_badge(card_idx, "Lỗi vào trận", THEME["red"])
            return False

        # 4. Chiến đấu tự động đến khi kết thúc
        if not self._execute_combat_loop(card_idx, stage_name, cfg["plans"], char_skill, pet_skill):
            return False

        # 5. Đóng hộp thoại sau trận
        for _ in range(cfg.get("post_1406", 3)):
            self.send_wlo_packet(bytes.fromhex("1406"))
            if not self._sleep_interruptible(0.25):
                return False
        self.send_wlo_packet(bytes.fromhex("2003"))
        if not self._sleep_interruptible(0.5):
            return False

        if cfg["num"] < 8:
            self._update_card_badge(card_idx, "Hoàn tất ✓", THEME["green"])
        else:
            self._update_card_badge(card_idx, "Hạ Boss ✓", THEME["cyan"])
        return True

    def _execute_reward_and_exit(self):
        self._update_card_badge(7, "Đi nhận quà...", THEME["magenta"])
        self.log("WALK", "[NHẬN THƯỞNG] Đang di chuyển tới NPC trả thưởng (4162, 1775)...")

        if not self._walk_path("NHẬN THƯỞNG", REWARD_WALK_PATH):
            return False

        self._update_card_badge(7, "Nhận thưởng...", THEME["magenta"])
        self.log("REWARD", "🎁 [NPC 0x15] Đang tương tác NPC trả thưởng (14011500 -> Opt 14)...")
        self.reward_received_event.clear()
        self.map_loaded_event.clear()

        for attempt in range(1, 4):
            if self.stop_requested or not self.auto_running:
                return False
            self.send_wlo_packet(bytes.fromhex("14011500"))
            if not self._sleep_interruptible(0.25):
                return False
            self.send_wlo_packet(bytes.fromhex("1406"))
            if not self._sleep_interruptible(0.25):
                return False
            self.send_wlo_packet(bytes.fromhex("20020e"))  # Option 14
            if not self._sleep_interruptible(0.35):
                return False
            self.send_wlo_packet(bytes.fromhex("1406"))

            if self.reward_received_event.wait(timeout=2.8):
                self.log("SUCCESS", f"🎁 [NPC 0x15] Đã nhận phần thưởng thành công (Lượt {attempt})!")
                break
            else:
                self.log("WARN", f"🎁 [NPC 0x15] Chưa thấy gói quà rơi, thử bấm lại lần {attempt + 1}...")

        # Chờ game tự đưa nhân vật thoát khỏi phụ bản
        self.log("INFO", "🚪 [TỰ ĐỘNG THOÁT] Đang chờ game đưa nhân vật rời khỏi phụ bản...")
        self.map_loaded_event.wait(timeout=4.5)
        if not self._sleep_interruptible(0.8):
            return False

        # Chuỗi đồng bộ cảnh sau khi ra ngoài sảnh map (theo đúng log f02)
        for pkt_hex, wait_s in (
            ("0c01", 0.2),
            ("1406", 0.2),
            ("20020e", 0.25),
            ("1736", 0.25),
            ("1736", 1.0),
        ):
            self.send_wlo_packet(bytes.fromhex(pkt_hex))
            if not self._sleep_interruptible(wait_s):
                return False

        self.log("SUCCESS", f"✨ [HOÀN TẤT PHỤ BẢN {DUNGEON_ID}] Đã nhận trọn vẹn phần thưởng và ra ngoài an toàn!")
        self._update_card_badge(7, "Thắng & Nhận Quà ✓", THEME["green"])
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
            # Cắn thuốc cho Nhân vật (0000)
            self.send_wlo_packet(bytes.fromhex(f"170f{slot_hex}010000"))
            self._sleep_interruptible(0.35)
            # Cắn thuốc cho Pet (ví dụ 0200 khớp log f02)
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
            self.lbl_stat_cbfa.config(text=f"🎁 Vật phẩm 0xCBFA: {self.stats_rewards.get(0xCBFA, 0)}")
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
    app = WLODungeon30014App(root)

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
