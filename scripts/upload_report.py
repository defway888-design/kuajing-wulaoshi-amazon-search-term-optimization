"""Read one Amazon Ads search-term CSV/XLSX into the shared dashboard payload.

The standard library is used so the packaged Skill has no host-specific runtime
or workbook dependency. Source account IDs are used only for validation.
"""

from __future__ import annotations

from collections import Counter
import csv
from decimal import Decimal, InvalidOperation
from pathlib import Path
import posixpath
import re
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile


NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
      "p": "http://schemas.openxmlformats.org/package/2006/relationships"}


def read_csv(path: Path) -> list[dict[str, str]]:
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if not reader.fieldnames:
                raise ValueError("表格没有表头")
            if len(reader.fieldnames) != len(set(reader.fieldnames)):
                raise ValueError("表格存在重复表头")
            return list(reader)
    except UnicodeDecodeError as error:
        raise ValueError("CSV 编码无法按 UTF-8 读取，请导出 UTF-8 CSV 或 XLSX") from error


def column_index(cell_ref: str) -> int:
    letters = re.match(r"[A-Z]+", cell_ref)
    if not letters:
        raise ValueError("XLSX 单元格坐标无效")
    result = 0
    for letter in letters.group():
        result = result * 26 + ord(letter) - 64
    return result - 1


def read_xlsx(path: Path) -> list[dict[str, str]]:
    try:
        with ZipFile(path) as book:
            workbook = ET.fromstring(book.read("xl/workbook.xml"))
            sheet = workbook.find("m:sheets/m:sheet", NS)
            if sheet is None:
                raise ValueError("XLSX 没有工作表")
            relationship = sheet.attrib.get("{" + NS["r"] + "}id")
            relations = ET.fromstring(book.read("xl/_rels/workbook.xml.rels"))
            match = next((node for node in relations if node.attrib.get("Id") == relationship), None)
            if match is None:
                raise ValueError("XLSX 首个工作表无法定位")
            target = match.attrib["Target"]
            sheet_path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
            shared = []
            if "xl/sharedStrings.xml" in book.namelist():
                strings = ET.fromstring(book.read("xl/sharedStrings.xml"))
                shared = ["".join(t.text or "" for t in si.findall(".//m:t", NS)) for si in strings.findall("m:si", NS)]
            percent_styles = set()
            if "xl/styles.xml" in book.namelist():
                styles = ET.fromstring(book.read("xl/styles.xml"))
                formats = {int(n.attrib["numFmtId"]): n.attrib.get("formatCode", "") for n in styles.findall("m:numFmts/m:numFmt", NS)}
                xfs = styles.find("m:cellXfs", NS)
                if xfs is not None:
                    for index, xf in enumerate(xfs):
                        fmt_id = int(xf.attrib.get("numFmtId", "0"))
                        if fmt_id in (9, 10) or "%" in formats.get(fmt_id, ""):
                            percent_styles.add(index)
            root = ET.fromstring(book.read(sheet_path))
            values = []
            for row in root.findall(".//m:sheetData/m:row", NS):
                cells = {}
                for cell in row.findall("m:c", NS):
                    index = column_index(cell.attrib.get("r", ""))
                    kind = cell.attrib.get("t")
                    if kind == "inlineStr":
                        value = "".join(t.text or "" for t in cell.findall(".//m:t", NS))
                    else:
                        node = cell.find("m:v", NS)
                        value = node.text if node is not None and node.text is not None else ""
                        if kind == "s" and value:
                            value = shared[int(value)]
                        elif value and kind not in ("s", "str", "e") and int(cell.attrib.get("s", "0")) in percent_styles:
                            value = str(Decimal(value) * 100) + "%"
                    cells[index] = value
                if cells:
                    values.append(cells)
            if not values:
                raise ValueError("XLSX 首个工作表为空")
            header = values[0]
            names = [str(header.get(i, "")).strip() for i in range(max(header) + 1)]
            if len([x for x in names if x]) != len(set(x for x in names if x)):
                raise ValueError("表格存在重复表头")
            return [{name: str(cells.get(i, "")) for i, name in enumerate(names) if name} for cells in values[1:]]
    except (KeyError, BadZipFile, ET.ParseError, IndexError, InvalidOperation) as error:
        raise ValueError("XLSX 文件结构或单元格值无法读取") from error


def decimal_value(value: str, field: str, line: int, *, required: bool = True) -> Decimal | None:
    cleaned = (value or "").strip().replace(",", "")
    if not cleaned:
        if required:
            raise ValueError(f"第 {line} 行缺少{field}")
        return None
    try:
        result = Decimal(cleaned)
    except InvalidOperation as error:
        raise ValueError(f"第 {line} 行{field}不是数字") from error
    if not result.is_finite() or result < 0 or result > Decimal("9007199254740991"):
        raise ValueError(f"第 {line} 行{field}超出合法范围")
    return result


def normalize_upload(path: Path) -> dict:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        source_rows = read_csv(path)
    elif suffix == ".xlsx":
        source_rows = read_xlsx(path)
    else:
        raise ValueError("上传模式支持 UTF-8 CSV 或 XLSX")
    if not source_rows:
        raise ValueError("上传表格没有数据行")
    headers = set(source_rows[0])
    required = {"搜索词", "广告活动编号", "广告活动名称", "点击量", "总成本", "预算货币"}
    missing = required - headers
    if missing or not ({"点击转化率", "购买量"} & headers):
        raise ValueError("表格缺少字段：" + "、".join(sorted(missing or {"点击转化率或购买量"})))
    account_ids = {(row.get("广告主账户 ID") or "").strip() for row in source_rows if (row.get("广告主账户 ID") or "").strip()}
    if len(account_ids) > 1:
        raise ValueError("上传表格包含多个广告主账户")
    currencies = {(row.get("预算货币") or "").strip() for row in source_rows if (row.get("预算货币") or "").strip()}
    if len(currencies) != 1:
        raise ValueError("上传表格的预算货币必须一致")
    currency = currencies.pop()
    counters = Counter()
    campaigns = {}
    campaign_labels = {}
    conflicting_campaigns = set()
    rows = []
    use_explicit = "点击转化率" in headers
    for line, source in enumerate(source_rows, start=2):
        query = (source.get("搜索词") or "").strip()
        if not query:
            counters["blankQuery"] += 1
            continue
        try:
            clicks = decimal_value(source.get("点击量", ""), "点击量", line)
            if clicks != clicks.to_integral_value():
                raise ValueError("点击量不是整数")
        except ValueError:
            counters["invalidClicks"] += 1
            continue
        try:
            spends = decimal_value(source.get("总成本", ""), "总成本", line, required=False)
        except ValueError:
            spends = None
            counters["invalidSpend"] += 1
        if use_explicit:
            rate = (source.get("点击转化率") or "").strip()
            try:
                if not rate.endswith("%"):
                    raise ValueError("缺少百分号")
                cvr = float(decimal_value(rate[:-1], "点击转化率", line))
            except ValueError:
                cvr = None
                counters["invalidRate"] += 1
        else:
            try:
                purchases = decimal_value(source.get("购买量", ""), "购买量", line)
                if purchases != purchases.to_integral_value():
                    raise ValueError("购买量不是整数")
                cvr = float(purchases / clicks * 100) if clicks else None
            except ValueError:
                cvr = None
                counters["invalidPurchases"] += 1
        campaign_id = (source.get("广告活动编号") or "").strip()
        campaign_name = (source.get("广告活动名称") or "").strip()
        campaign_key = campaign_id or f"missing:{line}"
        if campaign_key not in campaigns:
            campaigns[campaign_key] = "c" + str(len(campaigns) + 1)
        if campaign_id and campaign_name:
            if campaign_id in campaign_labels and campaign_labels[campaign_id] != campaign_name:
                conflicting_campaigns.add(campaign_id)
            campaign_labels[campaign_id] = campaign_name
        portfolio_id = (source.get("广告组合编号") or "").strip()
        portfolio_name = (source.get("广告组合名称") or "").strip()
        rows.append({"query": query, "profile": "p1", "shop": "上传的广告账户", "site": "", "country": "",
                     "currency": currency, "portfolio": portfolio_name or ("广告组合名称缺失" if portfolio_id else "未加入广告组合"),
                     "campaign": campaign_name or "活动信息不完整", "campaignKey": campaigns[campaign_key],
                     "group": (source.get("广告组名称") or "").strip(), "clicks": int(clicks),
                     "spends": float(spends) if spends is not None else None, "cvr": cvr,
                     "incompleteIdentity": not bool(campaign_id and campaign_name)})
    if not rows:
        raise ValueError("上传表格没有可用的客户搜索词明细")
    conflicting_keys = {campaigns[key] for key in conflicting_campaigns}
    for row in rows:
        if row["campaignKey"] in conflicting_keys:
            row["incompleteIdentity"] = True
    counters["conflictingCampaigns"] = len(conflicting_campaigns)
    counters["validRows"] = len(rows)
    counters["sourceRows"] = len(source_rows)
    return {"mode": "upload", "sites": [], "dateWindows": [], "profiles": [{"key": "p1", "shop": "上传的广告账户",
            "site": "", "country": "", "currency": currency}], "rows": rows, "initialWindow": "", "timezone": "",
            "initialSelection": {}, "meta": dict(counters)}
