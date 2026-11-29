import argparse
import json
from pathlib import Path
import sys
import tempfile
from read_reference import parse_payload


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("reference", type=Path)
    parser.add_argument("--query",default="")
    args=parser.parse_args()
    parse_payload(args.reference)
    frozen=args.reference.parent/"knowledge/recall.json"
    if frozen.exists():
        print(frozen.read_text())
        return
    for parent in Path(__file__).resolve().parents:
        if (parent/"darwin-console/xhs_wiki.py").is_file():
            sys.path.insert(0,str(parent/"darwin-console"))
            from xhs_wiki import snapshot
            with tempfile.TemporaryDirectory() as work:
                result=snapshot(Path(work),args.reference,args.query)
                print(json.dumps(result,ensure_ascii=False,indent=2))
            return
    raise SystemExit("该工作目录缺少冻结的知识快照")


if __name__=="__main__":
    main()
