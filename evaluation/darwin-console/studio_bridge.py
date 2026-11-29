"""Operator local adapter. Imports are read-only; delivery takes an explicit loopback target."""

import argparse
import http.client
from urllib.parse import urlsplit
from common import *
import studio


def service(url, extra_headers=None):
    dest = urlsplit(url)
    need(
        dest.scheme == "http"
        and dest.hostname in ("127.0.0.1", "localhost")
        and dest.path in ("", "/")
        and not dest.username
        and not dest.password
        and not dest.query
        and not dest.fragment,
        "请指定本机图序服务地址",
    )

    def request(route, payload=None):
        conn = http.client.HTTPConnection(dest.hostname, dest.port or 80, timeout=900)
        try:
            conn.request(
                "GET" if payload is None else "POST",
                "/api/workspace/" + route,
                body=canonical(payload) if payload is not None else None,
                headers={"Content-Type": "application/json", **(extra_headers or {})},
            )
            response = conn.getresponse()
            raw = response.read()
            need(
                200 <= response.status < 300,
                "图序返回 "
                + str(response.status)
                + " "
                + raw[:300].decode(errors="replace"),
                409,
            )
            return json.loads(raw)
        finally:
            conn.close()

    return request


def deliver(p, request, receipt_name="receipts.json"):
    packet = read(p / "handoff.json")
    need(packet, "请先确认创作要求", 409)
    s = read(p / "snapshot.json")
    with filelock(p / "delivery.lock"):
        receipts = read(p / receipt_name, {})
        if receipts.get("draw") and (not packet["compose"] or receipts.get("compose")):
            return receipts
        # Verify the target's card ownership and the reviewed revision before the first write.
        for card in s["cards"]:
            j = request("jobs/" + card["jobId"])
            need(
                j["drawId"] == s["drawId"]
                and j["sessionId"] == s["sessionId"]
                and j["customerId"] == s["customerId"]
                and j["status"] == "review"
                and all(j["plan"]["note"].get(k) == v for k, v in card["note"].items())
                and (j["result"].get("images") or [j["result"]["image"]]) ==
                    ["/api/media/" + name for name in card.get("images",[card["image"]])],
                "目标工作台的创作卡已变化，请重新冻结",
                409,
            )
        state = request("state")
        customer = next(
            (c for c in state["customers"] if c["id"] == s["customerId"]), None
        )
        need(
            customer and all(customer.get(k) == v for k, v in s["customer"].items()),
            "客户档案已变化，请在图序重新核对",
            409,
        )
        if packet["draw"].get("templateId"):
            card = s["cards"][0]
            template = next(
                (t for t in state["templates"] if t["id"] == card["templateId"]), None
            )
            need(
                template and template.get("detailRevision") == card["templateRevision"],
                "模板版本已变化，请重新核对",
                409,
            )
        for kind, route in (("compose", "compose"), ("draw", "draws")):
            if kind in receipts or not packet[kind]:
                continue
            result = request(route, packet[kind])
            if kind == "compose":
                need(
                    result.get("id")
                    and result.get("sources") == packet[kind]["sources"],
                    "组合稿回执无效",
                )
                receipts[kind] = dict(recordId=result["id"])
            else:
                need(
                    result.get("sessionId") == s["sessionId"]
                    and result.get("drawId")
                    and len(result.get("jobIds", [])) == 3,
                    "抽卡回执无效",
                )
                receipts[kind] = {
                    k: result[k] for k in ("sessionId", "drawId", "jobIds")
                }
            save(p / receipt_name, receipts)
        return receipts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=Path, default=CONSOLE / "runs")
    sub = parser.add_subparsers(dest="action", required=True)
    connect = sub.add_parser("connect")
    connect.add_argument("data", type=Path)
    imp = sub.add_parser("import")
    imp.add_argument("data", type=Path)
    imp.add_argument("draw_id")
    imp.add_argument("--sample", action="store_true")
    imp.add_argument("--parent")
    send = sub.add_parser("deliver")
    send.add_argument("batch")
    send.add_argument("--target", required=True)
    a = parser.parse_args()
    runs = a.runs.resolve()
    if a.action == "connect":
        studio.latest(a.data)
        save(studio.home(runs) / "source.json", dict(data=str(a.data.resolve())))
        print("已连接只读创作库")
    elif a.action == "import":
        p = studio.capture(
            runs,
            a.data,
            a.draw_id,
            a.sample,
            studio.directory(runs, a.parent) if a.parent else None,
        )
        print(p.name)
    else:
        print(
            json.dumps(
                deliver(studio.directory(runs, a.batch), service(a.target)),
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    main()
