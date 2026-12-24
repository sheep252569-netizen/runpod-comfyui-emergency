"""MIT: keep a real checkpoints directory from matching Jupyter's checkpoint API.

Use Jupyter's native authenticated ContentsHandler unchanged, at higher priority
only for this exact directory. File checkpoint/history routes remain untouched.
"""
from jupyter_server.services.contents.handlers import ContentsHandler

default_handlers = [
    (r"/api/contents(?P<path>/models/checkpoints)/?", ContentsHandler),
]
