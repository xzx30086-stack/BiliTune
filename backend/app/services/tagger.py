from __future__ import annotations

import base64
import io
import re
from pathlib import Path
from typing import Any

from mutagen.flac import FLAC, Picture
from mutagen.id3 import (
    APIC,
    COMM,
    ID3,
    TALB,
    TDAT,
    TDRC,
    TIT2,
    TPE1,
    TYER,
    USLT,
    ID3NoHeaderError,
)
from mutagen.mp4 import MP4, MP4Cover
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis
from PIL import Image

from app.models import TagPayload

_DATE_RE = re.compile(r"^(\d{4})(?:[-/.](\d{1,2})[-/.](\d{1,2}))?")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _detect_cover_mime_and_dimensions(
    cover_bytes: bytes, declared_mime: str = "image/jpeg"
) -> tuple[str, int, int]:
    mime = (declared_mime or "image/jpeg").strip().lower()
    if cover_bytes.startswith(_PNG_SIGNATURE):
        mime = "image/png"
    elif cover_bytes.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"

    width, height = 0, 0
    try:
        with Image.open(io.BytesIO(cover_bytes)) as img:
            width, height = img.size
            if img.format == "PNG":
                mime = "image/png"
            elif img.format in ("JPEG", "JPG"):
                mime = "image/jpeg"
    except Exception:
        pass

    return mime, width, height


def _build_flac_picture(cover_bytes: bytes, declared_mime: str = "image/jpeg") -> Picture:
    mime, width, height = _detect_cover_mime_and_dimensions(cover_bytes, declared_mime)
    pic = Picture()
    pic.type = 3  # Cover (front)
    pic.mime = mime
    pic.desc = "Cover"
    pic.width = width
    pic.height = height
    pic.depth = 24
    pic.colors = 0
    pic.data = cover_bytes
    return pic


def _write_mp4_tags(path: Path, payload: TagPayload) -> None:
    audio = MP4(path)
    if audio.tags is None:
        audio.add_tags()

    tags = audio.tags
    assert tags is not None

    tags["\xa9nam"] = [payload.title]
    # MP4 严禁传多元素列表，必须作为单字符串写入 1 元素列表，确保安卓与 Salt Player 完整读取
    tags["\xa9ART"] = [payload.artist]

    # 专辑仅在非空时写入，默认留空；严格不写 Album Artist (aART) 与 Track Number (trkn)
    album = payload.album.strip()
    if album:
        tags["\xa9alb"] = [album]
    else:
        tags.pop("\xa9alb", None)

    date_str = payload.date.strip()
    if date_str:
        tags["\xa9day"] = [date_str]
    else:
        tags.pop("\xa9day", None)

    if payload.comment.strip():
        tags["\xa9cmt"] = [payload.comment]
    else:
        tags.pop("\xa9cmt", None)

    if payload.lyrics.strip():
        tags["\xa9lyr"] = [payload.lyrics]
    else:
        tags.pop("\xa9lyr", None)

    if payload.cover_bytes:
        mime, _, _ = _detect_cover_mime_and_dimensions(payload.cover_bytes, payload.cover_mime)
        img_fmt = MP4Cover.FORMAT_PNG if mime == "image/png" else MP4Cover.FORMAT_JPEG
        tags["covr"] = [MP4Cover(payload.cover_bytes, imageformat=img_fmt)]

    audio.save()


def _write_mp3_tags(path: Path, payload: TagPayload) -> None:
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        tags = ID3()

    tags.delall("TIT2")
    tags.add(TIT2(encoding=1, text=[payload.title]))

    # ID3v2.3 + UTF-16 (encoding=1) 单字符串写入 TPE1，防 Windows 乱码且不被拆成 '/'
    tags.delall("TPE1")
    tags.add(TPE1(encoding=1, text=[payload.artist]))

    # 专辑仅非空写入；严格不写 TPE2 (Album Artist) 与 TRCK (Track Number)
    tags.delall("TALB")
    album = payload.album.strip()
    if album:
        tags.add(TALB(encoding=1, text=[album]))

    tags.delall("TYER")
    tags.delall("TDAT")
    tags.delall("TDRC")
    date_str = payload.date.strip()
    if date_str:
        m = _DATE_RE.match(date_str)
        if m:
            year = m.group(1)
            tags.add(TYER(encoding=1, text=[year]))
            if m.group(2) and m.group(3):
                mm = int(m.group(2))
                dd = int(m.group(3))
                if 1 <= mm <= 12 and 1 <= dd <= 31:
                    # ID3v2.3 规范中 TDAT 格式为 DDMM
                    tags.add(TDAT(encoding=1, text=[f"{dd:02d}{mm:02d}"]))
        else:
            tags.add(TDRC(encoding=1, text=[date_str]))

    tags.delall("COMM")
    if payload.comment.strip():
        tags.add(COMM(encoding=1, lang="zho", desc="", text=[payload.comment]))

    tags.delall("USLT")
    if payload.lyrics.strip():
        tags.add(USLT(encoding=1, lang="zho", desc="", text=payload.lyrics))

    if payload.cover_bytes:
        mime, _, _ = _detect_cover_mime_and_dimensions(payload.cover_bytes, payload.cover_mime)
        tags.delall("APIC")
        tags.add(
            APIC(
                encoding=3,
                mime=mime,
                type=3,
                desc="Cover",
                data=payload.cover_bytes,
            )
        )

    tags.update_to_v23()
    tags.save(path, v2_version=3)


def _apply_vorbis_text_tags(audio: FLAC | OggOpus | OggVorbis, payload: TagPayload) -> None:
    audio["TITLE"] = [payload.title]
    # Vorbis Comment 默认作为单字符串 "改编者; 原作者" 写入，配合 Salt Player 分隔符 `;`
    audio["ARTIST"] = [payload.artist]

    # 专辑仅非空写入；严格不写 ALBUMARTIST 与 TRACKNUMBER
    album = payload.album.strip()
    if album:
        audio["ALBUM"] = [album]
    else:
        audio.pop("ALBUM", None)

    date_str = payload.date.strip()
    if date_str:
        audio["DATE"] = [date_str]
    else:
        audio.pop("DATE", None)

    if payload.comment.strip():
        audio["DESCRIPTION"] = [payload.comment]
        audio["COMMENT"] = [payload.comment]
    else:
        audio.pop("DESCRIPTION", None)
        audio.pop("COMMENT", None)

    if payload.lyrics.strip():
        # 同时双写 LYRICS 与 UNSYNCEDLYRICS，通杀 Salt Player / foobar2000 / Mp3tag
        audio["LYRICS"] = [payload.lyrics]
        audio["UNSYNCEDLYRICS"] = [payload.lyrics]
    else:
        audio.pop("LYRICS", None)
        audio.pop("UNSYNCEDLYRICS", None)


def _write_flac_tags(path: Path, payload: TagPayload) -> None:
    audio = FLAC(path)
    _apply_vorbis_text_tags(audio, payload)

    if payload.cover_bytes:
        pic = _build_flac_picture(payload.cover_bytes, payload.cover_mime)
        audio.clear_pictures()
        audio.add_picture(pic)

    audio.save()


def _open_ogg_container(path: Path) -> OggOpus | OggVorbis:
    ext = path.suffix.lower()
    loaders = (OggOpus, OggVorbis) if ext == ".opus" else (OggVorbis, OggOpus)
    last_err: Exception | None = None
    for loader in loaders:
        try:
            return loader(path)
        except Exception as exc:
            last_err = exc
    raise ValueError(f"无法解析 Ogg/Opus 音频容器 ({path}): {last_err}")


def _write_ogg_tags(path: Path, payload: TagPayload) -> None:
    audio = _open_ogg_container(path)
    _apply_vorbis_text_tags(audio, payload)

    if payload.cover_bytes:
        pic = _build_flac_picture(payload.cover_bytes, payload.cover_mime)
        encoded = base64.b64encode(pic.write()).decode("ascii")
        audio["METADATA_BLOCK_PICTURE"] = [encoded]

    audio.save()


def write_audio_tags(audio_path: str | Path, payload: TagPayload) -> None:
    """
    Write metadata tags, bilingual LRC lyrics, and cover image into an audio file
    (.m4a/.mp4, .flac, .mp3, .opus/.ogg) following Salt Player compatibility rules.
    """
    path = Path(audio_path)
    if not path.is_file():
        raise FileNotFoundError(f"目标音频文件不存在: {path}")

    ext = path.suffix.lower()
    if ext in (".m4a", ".mp4"):
        _write_mp4_tags(path, payload)
    elif ext == ".flac":
        _write_flac_tags(path, payload)
    elif ext == ".mp3":
        _write_mp3_tags(path, payload)
    elif ext in (".opus", ".ogg"):
        _write_ogg_tags(path, payload)
    else:
        raise ValueError(f"不支持写入标签的音频格式: {ext}")


def update_audio_lyrics(audio_path: str | Path, lyrics_text: str) -> None:
    """原地仅更新已有音频文件的内嵌歌词标签（不改动封面、标题、艺术家等其他元数据，不重编码）。"""
    path = Path(audio_path)
    if not path.is_file():
        raise FileNotFoundError(f"目标音频文件不存在: {path}")

    clean_lyrics = (lyrics_text or "").strip()
    ext = path.suffix.lower()

    if ext in (".m4a", ".mp4"):
        audio = MP4(path)
        if audio.tags is None:
            audio.add_tags()
        assert audio.tags is not None
        if clean_lyrics:
            audio.tags["\xa9lyr"] = [clean_lyrics]
        else:
            audio.tags.pop("\xa9lyr", None)
        audio.save()
        return

    if ext == ".mp3":
        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            tags = ID3()
        tags.delall("USLT")
        if clean_lyrics:
            tags.add(USLT(encoding=1, lang="zho", desc="", text=clean_lyrics))
        tags.update_to_v23()
        tags.save(path, v2_version=3)
        return

    if ext == ".flac":
        audio_flac = FLAC(path)
        if clean_lyrics:
            audio_flac["LYRICS"] = [clean_lyrics]
            audio_flac["UNSYNCEDLYRICS"] = [clean_lyrics]
        else:
            audio_flac.pop("LYRICS", None)
            audio_flac.pop("UNSYNCEDLYRICS", None)
        audio_flac.save()
        return

    if ext in (".opus", ".ogg"):
        audio_ogg = _open_ogg_container(path)
        if clean_lyrics:
            audio_ogg["LYRICS"] = [clean_lyrics]
            audio_ogg["UNSYNCEDLYRICS"] = [clean_lyrics]
        else:
            audio_ogg.pop("LYRICS", None)
            audio_ogg.pop("UNSYNCEDLYRICS", None)
        audio_ogg.save()
        return

    raise ValueError(f"不支持更新歌词的音频格式: {ext}")


def _first_str(values: Any) -> str:
    if not values:
        return ""
    if isinstance(values, (list, tuple)):
        return str(values[0]) if values else ""
    return str(values)


def read_audio_tags_summary(audio_path: str | Path) -> dict[str, Any]:
    """
    Read back normalized metadata summary from an audio file for unit testing and verification.
    """
    path = Path(audio_path)
    if not path.is_file():
        raise FileNotFoundError(f"音频文件不存在: {path}")

    ext = path.suffix.lower()
    if ext in (".m4a", ".mp4"):
        audio = MP4(path)
        tags = audio.tags or {}
        covr_list = tags.get("covr") or []
        cover_bytes = bytes(covr_list[0]) if covr_list else b""
        cover_mime = ""
        if covr_list:
            fmt = getattr(covr_list[0], "imageformat", MP4Cover.FORMAT_JPEG)
            cover_mime = "image/png" if fmt == MP4Cover.FORMAT_PNG else "image/jpeg"
        trkn_list = tags.get("trkn") or []
        return {
            "format": ext.lstrip("."),
            "title": _first_str(tags.get("\xa9nam")),
            "artist": _first_str(tags.get("\xa9ART")),
            "artist_list": list(tags.get("\xa9ART") or []),
            "album": _first_str(tags.get("\xa9alb")),
            "album_artist": _first_str(tags.get("aART")),
            "track_number": str(trkn_list[0][0]) if trkn_list else "",
            "date": _first_str(tags.get("\xa9day")),
            "comment": _first_str(tags.get("\xa9cmt")),
            "lyrics": _first_str(tags.get("\xa9lyr")),
            "has_cover": bool(cover_bytes),
            "cover_size": len(cover_bytes),
            "cover_mime": cover_mime,
        }

    if ext == ".mp3":
        try:
            tags_v24 = ID3(path, translate=True)
            tags_raw = ID3(path, translate=False)
        except ID3NoHeaderError:
            return {
                "format": "mp3",
                "id3_version": None,
                "title": "",
                "artist": "",
                "artist_list": [],
                "album": "",
                "album_artist": "",
                "track_number": "",
                "date": "",
                "comment": "",
                "lyrics": "",
                "has_cover": False,
                "cover_size": 0,
                "cover_mime": "",
            }

        comm_frames = tags_v24.getall("COMM")
        uslt_frames = tags_v24.getall("USLT")
        apic_frames = tags_v24.getall("APIC")
        tpe1 = tags_v24.get("TPE1")
        tdrc = tags_v24.get("TDRC")
        tyer = tags_raw.get("TYER")
        tdat = tags_raw.get("TDAT")

        date_val = ""
        if tdrc and tdrc.text:
            date_val = str(tdrc.text[0])
        elif tyer and tyer.text:
            year_s = str(tyer.text[0])
            if tdat and tdat.text and len(str(tdat.text[0])) == 4:
                ddmm = str(tdat.text[0])
                date_val = f"{year_s}-{ddmm[2:4]}-{ddmm[0:2]}"
            else:
                date_val = year_s

        cover_bytes = bytes(apic_frames[0].data) if apic_frames else b""
        cover_mime = apic_frames[0].mime if apic_frames else ""
        return {
            "format": "mp3",
            "id3_version": tags_raw.version,
            "title": _first_str(tags_v24["TIT2"].text) if "TIT2" in tags_v24 else "",
            "artist": _first_str(tpe1.text) if tpe1 else "",
            "artist_list": list(tpe1.text) if tpe1 else [],
            "album": _first_str(tags_v24["TALB"].text) if "TALB" in tags_v24 else "",
            "album_artist": _first_str(tags_v24["TPE2"].text) if "TPE2" in tags_v24 else "",
            "track_number": _first_str(tags_v24["TRCK"].text) if "TRCK" in tags_v24 else "",
            "date": date_val,
            "comment": _first_str(comm_frames[0].text) if comm_frames else "",
            "lyrics": uslt_frames[0].text if uslt_frames else "",
            "has_cover": bool(cover_bytes),
            "cover_size": len(cover_bytes),
            "cover_mime": cover_mime,
        }

    if ext == ".flac":
        audio = FLAC(path)
        pics = audio.pictures
        cover_bytes = bytes(pics[0].data) if pics else b""
        cover_mime = pics[0].mime if pics else ""
        return {
            "format": "flac",
            "title": _first_str(audio.get("TITLE")),
            "artist": _first_str(audio.get("ARTIST")),
            "artist_list": list(audio.get("ARTIST") or []),
            "album": _first_str(audio.get("ALBUM")),
            "album_artist": _first_str(audio.get("ALBUMARTIST")),
            "track_number": _first_str(audio.get("TRACKNUMBER")),
            "date": _first_str(audio.get("DATE")),
            "comment": _first_str(audio.get("DESCRIPTION") or audio.get("COMMENT")),
            "description": _first_str(audio.get("DESCRIPTION")),
            "comment_raw": _first_str(audio.get("COMMENT")),
            "lyrics": _first_str(audio.get("LYRICS")),
            "unsynced_lyrics": _first_str(audio.get("UNSYNCEDLYRICS")),
            "has_cover": bool(cover_bytes),
            "cover_size": len(cover_bytes),
            "cover_mime": cover_mime,
        }

    if ext in (".opus", ".ogg"):
        audio = _open_ogg_container(path)
        cover_bytes = b""
        cover_mime = ""
        b64_pics = audio.get("METADATA_BLOCK_PICTURE") or []
        if b64_pics:
            pic = Picture(base64.b64decode(b64_pics[0]))
            cover_bytes = bytes(pic.data)
            cover_mime = pic.mime
        return {
            "format": ext.lstrip("."),
            "title": _first_str(audio.get("TITLE")),
            "artist": _first_str(audio.get("ARTIST")),
            "artist_list": list(audio.get("ARTIST") or []),
            "album": _first_str(audio.get("ALBUM")),
            "album_artist": _first_str(audio.get("ALBUMARTIST")),
            "track_number": _first_str(audio.get("TRACKNUMBER")),
            "date": _first_str(audio.get("DATE")),
            "comment": _first_str(audio.get("DESCRIPTION") or audio.get("COMMENT")),
            "description": _first_str(audio.get("DESCRIPTION")),
            "comment_raw": _first_str(audio.get("COMMENT")),
            "lyrics": _first_str(audio.get("LYRICS")),
            "unsynced_lyrics": _first_str(audio.get("UNSYNCEDLYRICS")),
            "has_cover": bool(cover_bytes),
            "cover_size": len(cover_bytes),
            "cover_mime": cover_mime,
        }

    raise ValueError(f"不支持读取标签的音频格式: {ext}")
