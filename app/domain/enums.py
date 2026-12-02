from enum import Enum


class RoomStatus(str, Enum):
    LOBBY = "lobby"
    STARTING = "starting"
    PLAYING = "playing"
    ENDED = "ended"


class Channel(str, Enum):
    TABLE = "table"
    DM = "dm"
    WHISPER = "whisper"
    SYSTEM = "system"


class Visibility(str, Enum):
    TABLE = "table"
    PUBLIC = "public"
    DM = "dm"


class AuthorType(str, Enum):
    PLAYER = "player"
    AI = "ai"
    DM = "dm"
    SYSTEM = "system"


class MessageKind(str, Enum):
    NARRATION = "narration"
    PLAYER = "player"
    SYSTEM = "system"
    DICE = "dice"
