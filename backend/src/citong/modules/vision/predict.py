import json
import sys
from pathlib import Path

from citong.modules.vision.baseline import infer

if __name__ == "__main__":
    result = infer(
        Path(sys.argv[1]).read_bytes(), expected_model_sha256=sys.argv[2], version=sys.argv[3]
    )
    print(json.dumps(result))
