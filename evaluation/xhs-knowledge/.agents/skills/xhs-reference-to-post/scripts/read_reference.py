import json
from pathlib import Path
import sys


def parse_payload(path):
    value = json.loads(Path(path).read_bytes())
    if value.get("code") != 0 or not isinstance(value.get("data"), dict):
        raise ValueError("参考解析响应无效")
    return value["data"]


if __name__ == "__main__":
    print(json.dumps(parse_payload(sys.argv[1]), ensure_ascii=False, indent=2))
