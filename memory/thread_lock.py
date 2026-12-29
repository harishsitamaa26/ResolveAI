"""Cross-process locks for local POSIX checkpoint stores."""
from contextlib import contextmanager
import fcntl
from functools import wraps
from hashlib import sha256


class ConversationBusy(RuntimeError):
    """Another worker owns this conversation. Refresh before retrying."""


@contextmanager
def thread_lock(path, thread_id):
    # Never unlink a lock file. A waiter and a new caller must see the same inode.
    path = path.resolve()
    directory = path.with_name(path.name + ".locks")
    directory.mkdir(mode=0o700, exist_ok=True)
    name = sha256(thread_id.encode()).hexdigest()
    with (directory / name).open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ConversationBusy("Conversation in progress. Refresh and try again.") from exc
        yield  # Closing the descriptor releases the lock, including on process exit.


def exclusive_turn(method):
    @wraps(method)
    def guarded(self, session_id, trusted_customer_id, *args, **kwargs):
        record = self.get_conversation(session_id, trusted_customer_id)
        with thread_lock(self.checkpoints.path, record.thread_id):
            return method(self, session_id, trusted_customer_id, *args, **kwargs)
    return guarded
