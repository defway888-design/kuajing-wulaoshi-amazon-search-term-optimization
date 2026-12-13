"""Small contract checks for CSV and dependency-free XLSX parsing."""

from pathlib import Path
import sys
import tempfile
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from upload_report import normalize_upload  # noqa: E402


with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    csv_path = root / "input.csv"
    csv_path.write_text(
        "搜索词,广告活动编号,广告活动名称,点击量,总成本,购买量,预算货币,点击转化率\n"
        "keyword,a,Campaign A,20,10,0,USD,120%\n"
        "keyword,b,Campaign B,10,8,7,USD,0%\n"
        "other,c,Campaign C,invalid,2,1,USD,10%\n", encoding="utf-8-sig")
    payload = normalize_upload(csv_path)
    assert payload["meta"]["validRows"] == 2
    assert payload["meta"]["invalidClicks"] == 1
    assert [r["cvr"] for r in payload["rows"]] == [120.0, 0.0]
    assert all("account" not in r for r in payload["rows"])

    xlsx_path = root / "input.xlsx"
    with ZipFile(xlsx_path, "w") as archive:
        archive.writestr("xl/workbook.xml", '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>')
        archive.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        archive.writestr("xl/styles.xml", '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="10"/></cellXfs></styleSheet>')
        archive.writestr("xl/sharedStrings.xml", '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>搜索词</t></si><si><t>广告活动编号</t></si><si><t>广告活动名称</t></si><si><t>点击量</t></si><si><t>总成本</t></si><si><t>预算货币</t></si><si><t>点击转化率</t></si><si><t>keyword</t></si><si><t>a</t></si><si><t>Campaign A</t></si><si><t>USD</t></si></sst>')
        header = "".join(f'<c r="{chr(65+i)}1" t="s"><v>{i}</v></c>' for i in range(7))
        data = ('<c r="A2" t="s"><v>7</v></c><c r="B2" t="s"><v>8</v></c>'
                '<c r="C2" t="s"><v>9</v></c><c r="D2"><v>20</v></c>'
                '<c r="E2"><v>10</v></c><c r="F2" t="s"><v>10</v></c>'
                '<c r="G2" s="1"><v>1.2</v></c>')
        archive.writestr("xl/worksheets/sheet1.xml", f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1">{header}</row><row r="2">{data}</row></sheetData></worksheet>')
    payload = normalize_upload(xlsx_path)
    assert payload["meta"]["validRows"] == 1
    assert payload["rows"][0]["cvr"] == 120.0
print("PASS: CSV and XLSX upload contracts")
