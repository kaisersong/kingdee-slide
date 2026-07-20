#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import posixpath
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


ROOT = Path(__file__).resolve().parents[1]
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
ASVG_NS = "http://schemas.microsoft.com/office/drawing/2016/SVG/main"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
NS = {"p": P_NS, "a": A_NS, "r": R_NS, "asvg": ASVG_NS, "rel": REL_NS}

LABELS = {
    51: (
        "客户体验", "信息系统", "物联网", "数据分析", "生态系统", "人工智能", "区块链", "云计算",
        "PBC", "EBC", "大数据", "商业价值", "机器人", "安全隐私", "风险监察", "隐私保护",
        "私有云", "公有云", "混合云", "用户", "低代码", "云原生", "KDDM", "5G",
    ),
    52: (
        "合并报表", "预算管理", "绩效分析", "多维建模", "规范脚本", "MDX查询", "查询引擎", "存储引擎",
        "计算引擎", "业务员", "IT开发师", "IT架构师", "数字大屏", "合同对比", "销售预测", "感知智能",
        "认知智能", "数据智能", "轻分析", "轻报表", "数据集成", "数据资产管理", "元数据管理", "数据开发",
    ),
    53: (
        "交通与运输", "现代农牧", "制造", "生命科学", "批发与零售", "政府与公共事业", "食品与日化", "快消品",
        "健康与医疗", "建筑与房地产", "高科技", "烟草", "化工", "能源", "教育", "金融",
        "水利电力", "钢铁冶金", "TMT", "餐饮与住宿", "基建地产", "出版与传媒", "国防军工", "综合集团",
    ),
}
IDS = {
    "客户体验": "customer-experience",
    "信息系统": "information-systems",
    "物联网": "internet-of-things",
    "数据分析": "data-analytics",
    "生态系统": "ecosystem",
    "人工智能": "artificial-intelligence",
    "区块链": "blockchain",
    "云计算": "cloud-computing",
    "PBC": "pbc",
    "EBC": "ebc",
    "大数据": "big-data",
    "商业价值": "business-value",
    "机器人": "robotics",
    "安全隐私": "security-privacy",
    "风险监察": "risk-monitoring",
    "隐私保护": "privacy-protection",
    "私有云": "private-cloud",
    "公有云": "public-cloud",
    "混合云": "hybrid-cloud",
    "用户": "users",
    "低代码": "low-code",
    "云原生": "cloud-native",
    "KDDM": "kddm",
    "5G": "5g",
    "合并报表": "consolidated-statements",
    "预算管理": "budget-management",
    "绩效分析": "performance-analysis",
    "多维建模": "multidimensional-modeling",
    "规范脚本": "rule-scripts",
    "MDX查询": "mdx-query",
    "查询引擎": "query-engine",
    "存储引擎": "storage-engine",
    "计算引擎": "compute-engine",
    "业务员": "business-user",
    "IT开发师": "it-developer",
    "IT架构师": "it-architect",
    "数字大屏": "digital-dashboard",
    "合同对比": "contract-comparison",
    "销售预测": "sales-forecast",
    "感知智能": "perceptual-intelligence",
    "认知智能": "cognitive-intelligence",
    "数据智能": "data-intelligence",
    "轻分析": "light-analytics",
    "轻报表": "light-reporting",
    "数据集成": "data-integration",
    "数据资产管理": "data-asset-management",
    "元数据管理": "metadata-management",
    "数据开发": "data-development",
    "交通与运输": "transportation",
    "现代农牧": "modern-agriculture",
    "制造": "manufacturing",
    "生命科学": "life-sciences",
    "批发与零售": "wholesale-retail",
    "政府与公共事业": "government-public-sector",
    "食品与日化": "food-household-care",
    "快消品": "consumer-goods",
    "健康与医疗": "health-medical",
    "建筑与房地产": "construction-real-estate",
    "高科技": "high-tech",
    "烟草": "tobacco",
    "化工": "chemicals",
    "能源": "energy",
    "教育": "education",
    "金融": "finance",
    "综合集团": "conglomerate",
    "水利电力": "water-electricity",
    "钢铁冶金": "steel-metallurgy",
    "TMT": "tmt",
    "餐饮与住宿": "hospitality",
    "基建地产": "infrastructure-real-estate",
    "出版与传媒": "publishing-media",
    "国防军工": "defense-industry",
}
BACKGROUND_MEDIA = {
    "group-cover": ("image1.jpeg", "backgrounds/group-cover.jpeg", ("cover",), "group cover background"),
    "group-agenda": ("image3.png", "backgrounds/group-agenda.png", ("agenda",), "group agenda background"),
    "group-section": ("image5.jpeg", "backgrounds/group-section.jpeg", ("section",), "group section background"),
    "group-closing": ("image12.jpeg", "backgrounds/group-closing.jpeg", ("closing",), "group closing background"),
    "group-thanks": ("image13.png", "backgrounds/group-thanks.png", ("closing",), "multilingual Thanks wordmark"),
}


@dataclass(frozen=True)
class GridItem:
    x: int
    y: int
    value: object


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _normalize_svg(payload: bytes) -> bytes:
    lines = payload.replace(b"\r\n", b"\n").replace(b"\r", b"\n").split(b"\n")
    return b"\n".join(line.rstrip(b" \t") for line in lines)


def _grid_sort(items: Iterable[GridItem]) -> list[GridItem]:
    ordered = sorted(items, key=lambda item: (item.y, item.x))
    rows: list[list[GridItem]] = []
    for item in ordered:
        if not rows or item.y - sum(value.y for value in rows[-1]) / len(rows[-1]) > 500_000:
            rows.append([item])
        else:
            rows[-1].append(item)
    if len(rows) != 3 or any(len(row) != 8 for row in rows):
        raise ValueError(f"expected a 3x8 icon grid, got {[len(row) for row in rows]}")
    return [item for row in rows for item in sorted(row, key=lambda item: item.x)]


def _relationships(archive: zipfile.ZipFile, slide: int) -> dict[str, str]:
    path = f"ppt/slides/_rels/slide{slide}.xml.rels"
    root = ET.fromstring(archive.read(path))
    return {
        relation.attrib["Id"]: posixpath.normpath(
            posixpath.join("ppt/slides", relation.attrib["Target"])
        )
        for relation in root.findall(f"{{{REL_NS}}}Relationship")
        if relation.attrib.get("Type", "").endswith("/image")
    }


def _slide_grid(archive: zipfile.ZipFile, slide: int) -> tuple[list[str], list[dict[str, str]]]:
    root = ET.fromstring(archive.read(f"ppt/slides/slide{slide}.xml"))
    rels = _relationships(archive, slide)
    expected = set(LABELS[slide if slide <= 53 else slide - 3])
    labels: list[GridItem] = []
    for shape in root.findall(".//p:sp", NS):
        text = "".join(node.text or "" for node in shape.findall(".//a:t", NS)).strip()
        if text not in expected:
            continue
        off = shape.find("./p:spPr/a:xfrm/a:off", NS)
        if off is None:
            raise ValueError(f"label has no geometry on slide {slide}: {text}")
        labels.append(GridItem(int(off.attrib["x"]), int(off.attrib["y"]), text))
    ordered_labels = [str(item.value) for item in _grid_sort(labels)]
    expected_labels = list(LABELS[slide if slide <= 53 else slide - 3])
    if ordered_labels != expected_labels:
        raise ValueError(f"label order mismatch on slide {slide}: {ordered_labels}")

    pictures: list[GridItem] = []
    for picture in root.findall(".//p:pic", NS):
        off = picture.find("./p:spPr/a:xfrm/a:off", NS)
        blip = picture.find(".//a:blip", NS)
        svg_blip = picture.find(".//asvg:svgBlip", NS)
        if off is None or blip is None or svg_blip is None:
            continue
        png_rid = blip.attrib.get(f"{{{R_NS}}}embed", "")
        svg_rid = svg_blip.attrib.get(f"{{{R_NS}}}embed", "")
        if png_rid not in rels or svg_rid not in rels:
            raise ValueError(f"unresolved icon relationship on slide {slide}")
        pictures.append(
            GridItem(
                int(off.attrib["x"]),
                int(off.attrib["y"]),
                {"png": rels[png_rid], "svg": rels[svg_rid]},
            )
        )
    ordered_pictures = [dict(item.value) for item in _grid_sort(pictures)]
    return ordered_labels, ordered_pictures


def _category(slide: int) -> str:
    return {51: "digital-technology", 52: "data-platform", 53: "industry"}[slide]


def extract(source: Path, output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    for relative in ("backgrounds", "icons/light", "icons/dark"):
        (output / relative).mkdir(parents=True, exist_ok=True)
    icon_entries: list[dict[str, object]] = []
    brand_assets: dict[str, object] = {}
    source_name = source.name

    with zipfile.ZipFile(source) as archive:
        for key, (media, relative, roles, usage) in BACKGROUND_MEDIA.items():
            payload = archive.read(f"ppt/media/{media}")
            destination = output / relative
            destination.write_bytes(payload)
            brand_assets[key] = {
                "file": relative,
                "sha256": _sha256(payload),
                "source": f"{source_name}:ppt/media/{media}",
                "roles": list(roles),
                "usage": usage,
                "license": "unknown",
                "distribution_scope": "internal",
                "source_evidence": f"direct extraction from {source_name} media part {media}",
            }

        for light_slide, dark_slide in ((51, 54), (52, 55), (53, 56)):
            labels, light_pictures = _slide_grid(archive, light_slide)
            dark_labels, dark_pictures = _slide_grid(archive, dark_slide)
            if dark_labels != labels:
                raise ValueError(f"light/dark label mismatch for slides {light_slide}/{dark_slide}")
            for label, light_picture, dark_picture in zip(
                labels, light_pictures, dark_pictures, strict=True
            ):
                icon_id = IDS[label]
                variants: dict[str, object] = {}
                for variant, slide, picture in (
                    ("light", light_slide, light_picture),
                    ("dark", dark_slide, dark_picture),
                ):
                    files: dict[str, object] = {}
                    for file_type in ("svg", "png"):
                        payload = archive.read(picture[file_type])
                        if file_type == "svg":
                            payload = _normalize_svg(payload)
                            from kingdee_slide.brand.icons import validate_svg_bytes

                            report = validate_svg_bytes(payload)
                            if not report.ok:
                                raise ValueError(
                                    f"unsafe SVG for {icon_id}: {', '.join(report.codes)}"
                                )
                        relative = f"icons/{variant}/{icon_id}.{file_type}"
                        (output / relative).write_bytes(payload)
                        files[file_type] = {
                            "file": relative,
                            "sha256": _sha256(payload),
                        }
                    variants[variant] = {
                        "source_slide": slide,
                        "files": files,
                    }
                icon_entries.append(
                    {
                        "id": icon_id,
                        "name_zh": label,
                        "aliases": [],
                        "category": _category(light_slide),
                        "variants": variants,
                        "license": "unknown",
                        "distribution_scope": "internal",
                        "provenance_certainty": "source-template-extracted",
                        "source_evidence": (
                            f"labels and a:blip/asvg:svgBlip relationships from slides "
                            f"{light_slide} and {dark_slide}"
                        ),
                    }
                )

    if len(icon_entries) != 72 or len({entry["id"] for entry in icon_entries}) != 72:
        raise ValueError("expected exactly 72 unique semantic icons")
    icon_manifest = {
        "version": 1,
        "asset_pack": "group-standard-2024-icons",
        "source_document": source_name,
        "icons": icon_entries,
    }
    (output / "icon-manifest.json").write_text(
        json.dumps(icon_manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    brand_manifest = {
        "version": 1,
        "asset_pack": "group-standard-2024",
        "assets": brand_assets,
    }
    (output / "manifest.json").write_text(
        json.dumps(brand_manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Extract reviewed Kingdee group backgrounds and semantic icons."
    )
    parser.add_argument("source", type=Path)
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "assets/brand/group-standard-2024",
    )
    args = parser.parse_args()
    if not args.source.is_file():
        parser.error(f"source PPTX not found: {args.source}")
    extract(args.source.resolve(), args.output.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
