"""测试夹具：不连库、不起真服务，只把 env 钉住。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

SERVICE_DIR = Path(__file__).resolve().parents[1]
if str(SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICE_DIR))

os.environ.setdefault("TRAIN_LOG_LEVEL", "warning")