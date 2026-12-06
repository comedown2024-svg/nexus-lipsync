"""يضيف مجلد الحزمة إلى مسار الاستيراد لكل الاختبارات."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "talabat_leads"))
