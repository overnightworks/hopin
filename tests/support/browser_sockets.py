class Sockets[Socket]:
    """A browser's sockets to the server, the latest of which is the one it speaks over."""

    sockets: list[Socket]

    @property
    def socket(self) -> Socket:
        return self.sockets[-1]
