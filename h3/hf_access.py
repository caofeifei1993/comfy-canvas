"""Session-only Hugging Face access for the selected private VM. No token in command history."""
import re
import secrets
import socket

from . import downloads


def valid(token):
    return isinstance(token, str) and bool(re.fullmatch(r"hf_[a-zA-Z0-9_-]{16,200}", token))


def listen(root):
    # The worker owns service.lock on this directory and runs with umask 077.
    path = root / "hf.sock"
    path.unlink(missing_ok=True)
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(str(path))
    listener.listen(1)
    listener.setblocking(False)
    return listener


def receive(listener):
    try:
        client, _ = listener.accept()
    except BlockingIOError:
        return
    with client:
        client.settimeout(2)
        try:
            with client.makefile("rb") as stream:
                data = stream.readline(256)
            if not data.endswith(b"\n"):
                return
            value = data[:-1].decode("ascii")
            if not value or valid(value):
                downloads.hf_access = value
                client.sendall(b"ok")
        except (OSError, UnicodeError):
            return


def update(session, directory, token):
    """Use a password prompt, never interpolate credentials into Python source or CLI argv."""
    from colab_cli.runtime import ColabRuntime
    if not re.fullmatch(r"frame_[a-f0-9]{24}", directory) or (token and not valid(token)):
        raise ValueError("授权参数无效")
    prompt = "frame-" + secrets.token_hex(16)
    code = f"""def _frame_access():
    import socket, getpass, pathlib
    paths = [pathlib.Path(d)/{directory!r}/'hf.sock' for d in ['/content', '/']]
    with socket.socket(socket.AF_UNIX) as channel:
        channel.settimeout(10)
        channel.connect(str(next(p for p in paths if p.is_socket())))
        channel.sendall((getpass.getpass({prompt!r}) + '\\n').encode('ascii'))
        assert channel.recv(2) == b'ok'
_frame_access()
del _frame_access"""
    runtime = ColabRuntime(url=session.url, token=session.token, kernel_id=session.kernel_id,
                           session_id=session.session_id, history=None)
    sent = False
    try:
        kernel = runtime.kernel_client
        def reply(msg):
            nonlocal sent
            content = msg["content"]
            if sent or not content.get("password") or content.get("prompt") != prompt:
                raise ValueError("授权请求已变化")
            sent = True
            kernel._manager.client.input(token)
        result = kernel.execute(code, allow_stdin=True, stdin_hook=reply, store_history=False,
                                silent=True, timeout=25)
        if not sent or result.get("status") != "ok":
            raise ValueError("授权未完成")
    finally:
        runtime.stop(shutdown_kernel=False)
