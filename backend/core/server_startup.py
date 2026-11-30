"""Non-destructive launch checks; never terminate another server."""
import socket


def ensure_port_available(host: str, port: int) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        # Windows must not reuse a listening socket owned by another process.
        # On POSIX/Linux, SO_REUSEADDR allows binding over TIME_WAIT sockets after a restart
        # while still raising EADDRINUSE if another server is actively listening.
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        elif hasattr(socket, "SO_REUSEADDR"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((host, port))
        except OSError as exc:
            raise RuntimeError(
                f"서버 주소 {host}:{port}에 연결할 수 없습니다. "
                "포트가 사용 중이면 기존 서버를 직접 종료하거나 NICEGUI_PORT를 바꿔 주세요."
            ) from exc
