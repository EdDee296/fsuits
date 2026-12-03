"""Write private simulation summaries and render a short terminal report."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def write_report(report, path, *, overwrite=False):
    """Publish a complete UTF-8 JSON file without leaving partial exports."""
    target = Path(path)
    if not overwrite and os.path.lexists(target):
        raise FileExistsError(target)
    encoded = (json.dumps(report, indent=2, allow_nan=False) + '\n').encode('utf-8')
    temporary = None
    try:
        with NamedTemporaryFile(dir=target.parent, prefix='.pbot-sim-', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        if overwrite:
            os.replace(temporary, target)
        elif os.name == 'nt':
            # Windows rename fails atomically when the destination exists.
            os.rename(temporary, target)
        else:
            os.link(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
