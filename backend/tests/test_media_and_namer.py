from __future__ import annotations

import io
import struct
import sys
from pathlib import Path

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import ID3
from mutagen.mp4 import MP4
from mutagen.ogg import OggPage
from PIL import Image, ImageDraw

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.models import (  # noqa: E402
    TagPayload,
    compose_final_artist,
    compose_final_comment,
    compose_final_title,
)
from app.services.cover import process_cover, process_cover_file  # noqa: E402
from app.services.namer import (  # noqa: E402
    DEFAULT_FILENAME_TEMPLATE,
    render_filename_stem,
    resolve_output_path,
    sanitize_filename_component,
)
from app.services.tagger import read_audio_tags_summary, write_audio_tags  # noqa: E402


# ---------------------------------------------------------------------------
# 纯 Python 最小合法音频样本与测试图片构造工具（无需依赖外部真实文件或 ffmpeg）
# ---------------------------------------------------------------------------


def make_test_image_bytes(
    width: int = 1920,
    height: int = 1080,
    fmt: str = "PNG",
    mode: str = "RGBA",
) -> bytes:
    img = Image.new(mode, (width, height), (30, 144, 255, 255) if mode == "RGBA" else (30, 144, 255))
    draw = ImageDraw.Draw(img)
    # 在中央绘制醒目色块，便于验证居中裁剪与模糊填充
    cx, cy = width // 2, height // 2
    r = min(width, height) // 4
    fill = (255, 180, 40, 255) if mode == "RGBA" else (255, 180, 40)
    draw.rectangle((cx - r, cy - r, cx + r, cy + r), fill=fill)
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def create_minimal_mp3(path: Path) -> Path:
    # 标准 MPEG-1 Layer 3, 128kbps, 44100Hz 静音帧 (每帧 417 字节)
    frame = b"\xff\xfb\x90\x64" + (b"\x00" * 413)
    path.write_bytes(frame * 12)
    return path


def create_minimal_flac(path: Path) -> Path:
    # 'fLaC' + 最后一个元数据块 STREAMINFO (0x80, 长度 34 字节)
    # 44100Hz, 双声道 (ch-1=1), 16bit (bps-1=15), 4410 采样点 (0.1s)
    packed_info = (44100 << 44) | (1 << 41) | (15 << 36) | 4410
    streaminfo = struct.pack(
        ">HH3s3sQ16s",
        4096,
        4096,
        b"\x00\x00\x00",
        b"\x00\x00\x00",
        packed_info,
        b"\x00" * 16,
    )
    path.write_bytes(b"fLaC\x80\x00\x00\x22" + streaminfo)
    return path


def create_minimal_m4a(path: Path) -> Path:
    def box(btype: bytes, payload: bytes) -> bytes:
        return struct.pack(">I4s", 8 + len(payload), btype) + payload

    def fullbox(btype: bytes, ver: int, flags: int, payload: bytes) -> bytes:
        return box(btype, struct.pack(">I", (ver << 24) | flags) + payload)

    ftyp = box(b"ftyp", b"M4A \x00\x00\x02\x00M4A mp42isom")
    mvhd = fullbox(
        b"mvhd",
        0,
        0,
        struct.pack(
            ">IIIIIIH10s9I6I",
            0,
            0,
            44100,
            4410,
            0x00010000,
            0x0100 << 16,
            0,
            b"\x00" * 10,
            0x00010000,
            0,
            0,
            0,
            0x00010000,
            0,
            0,
            0,
            0x40000000,
            0,
            0,
            0,
            0,
            0,
            2,
        ),
    )
    tkhd = fullbox(
        b"tkhd",
        0,
        1,
        struct.pack(
            ">III4sI8sHHHH9III",
            0,
            0,
            1,
            b"\x00" * 4,
            4410,
            b"\x00" * 8,
            0,
            0,
            0x0100,
            0,
            0x00010000,
            0,
            0,
            0,
            0x00010000,
            0,
            0,
            0,
            0x40000000,
            0,
            0,
        ),
    )
    mdhd = fullbox(b"mdhd", 0, 0, struct.pack(">IIIIHH", 0, 0, 44100, 4410, 0x55C4, 0))
    hdlr = fullbox(
        b"hdlr", 0, 0, struct.pack(">I4s12s", 0, b"soun", b"\x00" * 12) + b"SoundHandler\x00"
    )
    smhd = fullbox(b"smhd", 0, 0, struct.pack(">HH", 0, 0))
    dref = fullbox(b"dref", 0, 0, struct.pack(">I", 1) + fullbox(b"url ", 0, 1, b""))
    dinf = box(b"dinf", dref)
    esds = fullbox(
        b"esds",
        0,
        0,
        b"\x03\x19\x00\x01\x00\x04\x11\x40\x15\x00\x00\x00\x00\x01\xf4\x00\x00\x01\xf4\x00"
        b"\x05\x02\x12\x10\x06\x01\x02",
    )
    mp4a = box(
        b"mp4a",
        struct.pack(">6sH8sHHHHI", b"\x00" * 6, 1, b"\x00" * 8, 2, 16, 0, 0, 44100 << 16) + esds,
    )
    stsd = fullbox(b"stsd", 0, 0, struct.pack(">I", 1) + mp4a)
    stts = fullbox(b"stts", 0, 0, struct.pack(">I", 0))
    stsc = fullbox(b"stsc", 0, 0, struct.pack(">I", 0))
    stsz = fullbox(b"stsz", 0, 0, struct.pack(">II", 0, 0))
    stco = fullbox(b"stco", 0, 0, struct.pack(">I", 0))
    stbl = box(b"stbl", stsd + stts + stsc + stsz + stco)
    minf = box(b"minf", smhd + dinf + stbl)
    mdia = box(b"mdia", mdhd + hdlr + minf)
    trak = box(b"trak", tkhd + mdia)
    moov = box(b"moov", mvhd + trak)
    mdat = box(b"mdat", b"\x00" * 32)
    path.write_bytes(ftyp + moov + mdat)
    return path


def create_minimal_opus(path: Path) -> Path:
    p1 = OggPage()
    p1.serial = 1
    p1.sequence = 0
    p1.first = True
    p1.position = 0
    p1.packets = [b"OpusHead" + struct.pack("<BBHIhB", 1, 2, 312, 48000, 0, 0)]

    p2 = OggPage()
    p2.serial = 1
    p2.sequence = 1
    p2.position = 0
    p2.packets = [b"OpusTags" + struct.pack("<I", 8) + b"bilitune" + struct.pack("<I", 0)]

    p3 = OggPage()
    p3.serial = 1
    p3.sequence = 2
    p3.last = True
    p3.position = 960
    p3.packets = [b"\xfc\x00\x00"]

    path.write_bytes(p1.write() + p2.write() + p3.write())
    return path


# ---------------------------------------------------------------------------
# 1. 封面 3 种处理模式测试
# ---------------------------------------------------------------------------


class TestCoverProcessing:
    def test_crop_square_downscales_to_target_size(self) -> None:
        raw = make_test_image_bytes(1920, 1080, fmt="PNG", mode="RGBA")
        jpeg_bytes, mime = process_cover(raw, mode="crop_square", target_size=1000)
        assert mime == "image/jpeg"
        assert jpeg_bytes.startswith(b"\xff\xd8\xff")

        with Image.open(io.BytesIO(jpeg_bytes)) as out:
            assert out.format == "JPEG"
            assert out.mode == "RGB"
            assert out.size == (1000, 1000)

    def test_crop_square_preserves_smaller_short_side_without_upscaling(self) -> None:
        raw = make_test_image_bytes(640, 360, fmt="JPEG", mode="RGB")
        jpeg_bytes, mime = process_cover(raw, mode="crop_square", target_size=1000)
        assert mime == "image/jpeg"
        with Image.open(io.BytesIO(jpeg_bytes)) as out:
            assert out.format == "JPEG"
            assert out.size == (360, 360)

    def test_original_preserves_aspect_ratio_and_caps_at_1600(self) -> None:
        raw_large = make_test_image_bytes(2560, 1440, fmt="PNG", mode="RGBA")
        jpeg_large, mime = process_cover(raw_large, mode="original")
        assert mime == "image/jpeg"
        with Image.open(io.BytesIO(jpeg_large)) as out:
            assert out.format == "JPEG"
            assert out.mode == "RGB"
            assert out.size == (1600, 900)

        raw_medium = make_test_image_bytes(1280, 720, fmt="JPEG", mode="RGB")
        jpeg_medium, _ = process_cover(raw_medium, mode="original")
        with Image.open(io.BytesIO(jpeg_medium)) as out2:
            assert out2.size == (1280, 720)

    def test_blur_square_creates_square_canvas_with_darkened_blur_and_file_helper(
        self, tmp_path: Path
    ) -> None:
        cover_file = tmp_path / "raw_cover.png"
        cover_file.write_bytes(make_test_image_bytes(1600, 900, fmt="PNG", mode="RGBA"))

        jpeg_bytes, mime = process_cover_file(cover_file, mode="blur_square", target_size=800)
        assert mime == "image/jpeg"
        with Image.open(io.BytesIO(jpeg_bytes)) as out:
            assert out.format == "JPEG"
            assert out.mode == "RGB"
            assert out.size == (800, 800)
            # 顶部高斯模糊+暗化背景像素亮度应明显低于画面正中央的亮黄色块
            top_bar_pixel = out.getpixel((400, 20))
            center_pixel = out.getpixel((400, 400))
            assert sum(top_bar_pixel) < sum(center_pixel)


# ---------------------------------------------------------------------------
# 2. 文件名渲染、正则替换、非法字符清洗与重名 BV 兜底测试
# ---------------------------------------------------------------------------


class TestNamerService:
    def test_default_template_with_and_without_version(self) -> None:
        title_with_ver = compose_final_title("晴天", "温柔女声钢琴版")
        artist = compose_final_artist(["折原露露"], ["周杰伦"])
        stem_ver = render_filename_stem(
            DEFAULT_FILENAME_TEMPLATE,
            title=title_with_ver,
            artist=artist,
        )
        assert stem_ver == "晴天（温柔女声钢琴版） - 折原露露; 周杰伦"

        # 版本为空时省略括号
        title_no_ver = compose_final_title("晴天", "")
        stem_no_ver = render_filename_stem(
            DEFAULT_FILENAME_TEMPLATE,
            title=title_no_ver,
            artist=artist,
        )
        assert stem_no_ver == "晴天 - 折原露露; 周杰伦"
        assert "（" not in stem_no_ver and "）" not in stem_no_ver

    def test_custom_placeholders_and_user_regex(self) -> None:
        stem = render_filename_stem(
            "[{bvid}] {original_title} ({arranger} Cover {original_artist})",
            title="晴天（钢琴版）",
            artist="折原露露; 周杰伦",
            original_title="晴天",
            version="钢琴版",
            arranger="折原露露",
            original_artist="周杰伦",
            bvid="BV1xx411c7mD",
            uploader="折原露露Official",
            regex_pattern=r"\s+Cover\s+",
            regex_replacement=" × ",
        )
        assert stem == "[BV1xx411c7mD] 晴天 (折原露露 × 周杰伦)"

    def test_invalid_regex_raises_readable_value_error(self) -> None:
        with pytest.raises(ValueError, match="自定义文件名正则表达式语法错误"):
            render_filename_stem(
                DEFAULT_FILENAME_TEMPLATE,
                title="晴天",
                artist="周杰伦",
                regex_pattern="[unclosed_group",
                regex_replacement="",
            )

    def test_illegal_characters_and_trailing_dots_sanitization(self) -> None:
        dirty = '  Re:Zero / ゼロ? "Stay*Alive" <OST>|Part\\1... . '
        cleaned = sanitize_filename_component(dirty)
        assert cleaned == "Re：Zero ／ ゼロ？ 'Stay_Alive' _OST__Part_1"
        assert not cleaned.endswith(".")
        assert not cleaned.endswith(" ")

        # 清洗后若为空则回退到 bvid 或 untitled
        fallback = render_filename_stem(
            "{title}",
            title="...",
            artist="",
            bvid="BV1fallback99",
        )
        assert fallback == "BV1fallback99"

    def test_resolve_output_path_dir_structures_and_bvid_collision_fallback(
        self, tmp_path: Path
    ) -> None:
        stem = "晴天 - 折原露露; 周杰伦"
        bvid = "BV1abc123456"

        # 1. 初次生成（flat）
        p1 = resolve_output_path(tmp_path, stem, ".m4a", dir_structure="flat", bvid=bvid)
        assert p1 == tmp_path / "晴天 - 折原露露; 周杰伦.m4a"
        p1.write_bytes(b"existing-audio-1")

        # 2. 同名冲突 -> 优先追加 [BV号]
        p2 = resolve_output_path(tmp_path, stem, "m4a", dir_structure="flat", bvid=bvid)
        assert p2 == tmp_path / "晴天 - 折原露露; 周杰伦 [BV1abc123456].m4a"
        p2.write_bytes(b"existing-audio-2")

        # 3. 含 [BV号] 仍冲突（例如同视频多 P 同曲名） -> 追加 (2), (3)
        p3 = resolve_output_path(tmp_path, stem, ".m4a", dir_structure="flat", bvid=bvid)
        assert p3 == tmp_path / "晴天 - 折原露露; 周杰伦 [BV1abc123456] (2).m4a"
        p3.write_bytes(b"existing-audio-3")

        p4 = resolve_output_path(tmp_path, stem, ".m4a", dir_structure="flat", bvid=bvid)
        assert p4 == tmp_path / "晴天 - 折原露露; 周杰伦 [BV1abc123456] (3).m4a"

        # 原文件绝未被覆盖
        assert p1.read_bytes() == b"existing-audio-1"
        assert p2.read_bytes() == b"existing-audio-2"

        # 4. 子目录分层：by_artist 与 by_uploader
        p_artist = resolve_output_path(
            tmp_path,
            stem,
            "flac",
            dir_structure="by_artist",
            primary_artist="折原露露",
            uploader="折原露露Official",
            bvid=bvid,
        )
        assert p_artist == tmp_path / "折原露露" / "晴天 - 折原露露; 周杰伦.flac"

        p_up = resolve_output_path(
            tmp_path,
            stem,
            "mp3",
            dir_structure="by_uploader",
            primary_artist="折原露露",
            uploader="折原露露:Official?",
            bvid=bvid,
        )
        assert p_up == tmp_path / "折原露露：Official？" / "晴天 - 折原露露; 周杰伦.mp3"

    def test_regex_rules_chain_in_order(self) -> None:
        stem = render_filename_stem(
            "{title} - {artist}",
            title="《晴天》（温柔女声钢琴版）",
            artist="折原露露; 周杰伦",
            regex_rules=[
                (r"[《》【】\[\]]", ""),
                (r"（([^）]*)）", r"(\1)"),
                (r";\s+([^;]+)$", r" (feat. \1)"),
            ],
        )
        assert stem == "晴天(温柔女声钢琴版) - 折原露露 (feat. 周杰伦)"


# ---------------------------------------------------------------------------
# 3. 多格式标签写入与回读一致性测试（.mp3 / .flac / .m4a / .opus）
# ---------------------------------------------------------------------------


BILINGUAL_LRC_SAMPLE = (
    "[00:12.34]君の前前前世から僕は 君を探しはじめたよ\n"
    "[00:12.34]早从你的前前前世起 我就开始寻觅你了啊\n"
    "[00:17.80]そのぶきっちょな笑い方をめがけて やってきたんだよ\n"
    "[00:17.80]追寻着你那略显笨拙的笑容 我一路赶来了啊"
)


class TestMultiFormatTagger:
    @pytest.mark.parametrize(
        ("ext", "builder"),
        [
            (".mp3", create_minimal_mp3),
            (".flac", create_minimal_flac),
            (".m4a", create_minimal_m4a),
            (".opus", create_minimal_opus),
        ],
    )
    def test_write_and_read_full_tags_across_formats(
        self, tmp_path: Path, ext: str, builder
    ) -> None:
        audio_file = builder(tmp_path / f"sample{ext}")
        cover_jpeg, cover_mime = process_cover(
            make_test_image_bytes(1280, 720), mode="crop_square", target_size=600
        )

        title = compose_final_title("前前前世", "温柔女声吉他版")
        artist = compose_final_artist(["折原露露"], ["RADWIMPS"])
        comment = compose_final_comment(
            "动画电影《你的名字。》主题曲",
            "BV1xx411c7mD",
            "https://www.bilibili.com/video/BV1xx411c7mD",
        )

        payload = TagPayload(
            title=title,
            artist=artist,
            album="",  # 默认留空
            date="2024-05-20",
            comment=comment,
            lyrics=BILINGUAL_LRC_SAMPLE,
            cover_bytes=cover_jpeg,
            cover_mime=cover_mime,
        )

        write_audio_tags(audio_file, payload)
        summary = read_audio_tags_summary(audio_file)

        assert summary["title"] == "前前前世（温柔女声吉他版）"
        # 艺术家必须作为单个字符串写入，严禁被拆分成多元素或被拼成 '/'
        assert summary["artist"] == "折原露露; RADWIMPS"
        assert summary["artist_list"] == ["折原露露; RADWIMPS"]

        # 专辑默认留空，且严禁默认写入 Album Artist 与 Track Number
        assert summary["album"] == ""
        assert summary["album_artist"] == ""
        assert summary["track_number"] == ""

        assert summary["date"] == "2024-05-20"
        assert summary["comment"] == comment
        assert summary["lyrics"] == BILINGUAL_LRC_SAMPLE
        assert summary["has_cover"] is True
        assert summary["cover_size"] == len(cover_jpeg)
        assert summary["cover_mime"] == "image/jpeg"

        # 格式专属合规细节核验
        if ext == ".mp3":
            raw_id3 = ID3(audio_file, translate=False)
            assert raw_id3.version == (2, 3, 0)
            assert raw_id3["TYER"].text == ["2024"]
            assert raw_id3["TDAT"].text == ["2005"]  # DDMM = 20 May
            assert "TALB" not in raw_id3
            assert "TPE2" not in raw_id3
            assert "TRCK" not in raw_id3
        elif ext == ".m4a":
            mp4 = MP4(audio_file)
            assert mp4.tags is not None
            assert mp4.tags["\xa9ART"] == ["折原露露; RADWIMPS"]
            assert "\xa9alb" not in mp4.tags
            assert "aART" not in mp4.tags
            assert "trkn" not in mp4.tags
        elif ext in (".flac", ".opus"):
            # FLAC / Opus 必须同时双写 LYRICS 与 UNSYNCEDLYRICS，且同时写 DESCRIPTION 与 COMMENT
            assert summary["unsynced_lyrics"] == BILINGUAL_LRC_SAMPLE
            assert summary["description"] == comment
            assert summary["comment_raw"] == comment
            if ext == ".flac":
                flac_obj = FLAC(audio_file)
                assert len(flac_obj.pictures) == 1
                assert flac_obj.pictures[0].type == 3
                assert flac_obj.pictures[0].width == 600
                assert flac_obj.pictures[0].height == 600

    @pytest.mark.parametrize(
        ("ext", "builder"),
        [
            (".mp3", create_minimal_mp3),
            (".flac", create_minimal_flac),
            (".m4a", create_minimal_m4a),
        ],
    )
    def test_optional_non_empty_album_and_subsequent_clear(
        self, tmp_path: Path, ext: str, builder
    ) -> None:
        audio_file = builder(tmp_path / f"album_test{ext}")
        write_audio_tags(
            audio_file,
            TagPayload(title="晴天", artist="折原露露; 周杰伦", album="深夜钢琴翻唱集"),
        )
        assert read_audio_tags_summary(audio_file)["album"] == "深夜钢琴翻唱集"

        # 再次以空专辑写入时应清除旧专辑字段
        write_audio_tags(
            audio_file,
            TagPayload(title="晴天", artist="折原露露; 周杰伦", album="   "),
        )
        summary = read_audio_tags_summary(audio_file)
        assert summary["album"] == ""
        assert summary["album_artist"] == ""
        assert summary["track_number"] == ""
