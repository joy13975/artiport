import mimetypes
import re
from pathlib import PurePosixPath

# The slim server image and desktop hosts disagree on several browser media types.
_MEDIA_TYPES = {
    ".aac": "audio/aac",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".mp3": "audio/mpeg",
    ".mp4": "video/mp4",
    ".oga": "audio/ogg",
    ".ogg": "audio/ogg",
    ".ogv": "video/ogg",
    ".opus": "audio/ogg",
    ".vtt": "text/vtt",
    ".wav": "audio/wav",
    ".weba": "audio/webm",
    ".webm": "video/webm",
}


def content_type(path):
    return (
        _MEDIA_TYPES.get(PurePosixPath(path).suffix.lower())
        or mimetypes.guess_type(path)[0]
        or "application/octet-stream"
    )


_MARKUP = re.compile(rb"<!--|<!|<\?|<[A-Za-z]")
_COMMENT_END = re.compile(rb"--!?>")
_DELIMITER = re.compile(rb"[\"'>]")


def _tag_end(data, offset):
    while match := _DELIMITER.search(data, offset):
        delimiter = data[match.start() : match.end()]
        if delimiter == b">":
            return match.end()
        closing = data.find(delimiter, match.end())
        if closing < 0:
            return len(data)
        offset = closing + 1
    return len(data)


def navigation_offset(data):
    # Scan only the prolog, without copying large comments or decoding the payload.
    offset = 0
    while match := _MARKUP.search(data, offset):
        start = match.start()
        if data.startswith(b"<!--", start):
            closing = _COMMENT_END.search(data, match.end())
            if closing is None:
                return len(data)
            offset = closing.end()
        elif data[start + 1 : start + 2] in {b"!", b"?"}:
            offset = _tag_end(data, match.end())
        else:
            name = data[start + 1 : start + 5].lower()
            boundary = data[start + 5 : start + 6] in b" \t\n\f\r/>"
            if boundary and name in {b"html", b"head"}:
                offset = _tag_end(data, match.end())
                if name == b"head":
                    return offset
            else:
                return start
    return len(data)
