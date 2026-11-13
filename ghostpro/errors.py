class GhostProError(RuntimeError):
    """Temel hata sınıfı."""


class DeviceNotFoundError(GhostProError):
    """Desteklenen cihaz bulunamadı."""


class PermissionDeniedError(GhostProError):
    """/dev/hidraw düğümüne erişim izni yok (udev kuralı gerekli)."""


class DeviceTimeoutError(GhostProError):
    """Cihaz zamanında yanıt vermedi."""


class DeviceDisconnectedError(GhostProError):
    """Cihaz bağlantısı koptu."""


class DeviceStatusError(GhostProError):
    """Cihaz hata durumu döndürdü."""

    def __init__(self, command: int, status: int) -> None:
        super().__init__(f"Komut 0x{command:02x} cihaz hatası döndürdü: 0x{status:02x}")
        self.command = command
        self.status = status


class ProtocolError(GhostProError):
    """Beklenmeyen veya bozuk yanıt."""


class VerificationError(ProtocolError):
    """Yazılan veri geri okunduğunda eşleşmedi."""
