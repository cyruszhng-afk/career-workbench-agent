"""Render resumes with a shared A4 layout for preview and download."""

from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from PIL import Image, ImageOps
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.platypus import Image as PdfImage
from reportlab.platypus.doctemplate import LayoutError

from app.layout import LAYOUT_PRESETS, normalize_density
from app.rendering import markdown
from app.services import UserError, required

FONT = "NotoSansSC"
FONT_DIR = Path(__file__).parent / "fonts"
pdfmetrics.registerFont(TTFont(FONT, FONT_DIR / "NotoSansSC-Regular.ttf"))
pdfmetrics.registerFont(TTFont(FONT + "-Bold", FONT_DIR / "NotoSansSC-SemiBold.ttf"))
pdfmetrics.registerFontFamily(
    FONT, normal=FONT, bold=FONT + "-Bold", italic=FONT, boldItalic=FONT + "-Bold"
)


class TooLong(UserError):
    def __init__(self):
        super().__init__("内容超出一页 A4。请精简正文后重新导出，系统未截断内容。", 422)


def inline_text(token):
    parts = []
    for child in token.children or []:
        if child.type in ("text", "code_inline", "html_inline"):
            parts.append(escape(child.content))
        elif child.type in ("softbreak", "hardbreak"):
            parts.append("<br/>")
        elif child.type in ("strong_open", "strong_close"):
            parts.append("<b>" if child.type == "strong_open" else "</b>")
        elif child.type in ("em_open", "em_close"):
            parts.append("<i>" if child.type == "em_open" else "</i>")
        elif child.type == "image":
            parts.append(escape(child.content))
    return "".join(parts)


def resume_pdf(
    text: str,
    photo_bytes: bytes | None = None,
    layout_density: str = "standard",
    *,
    allow_multiple_pages: bool = False,
) -> bytes:
    required(text, "简历正文")
    preset = LAYOUT_PRESETS[normalize_density(layout_density)]
    font_size = preset["font_size"]
    margin = preset["margin_mm"] * mm
    supported = pdfmetrics.getFont(FONT).face.charToGlyph
    missing = sorted({c for c in text if ord(c) not in supported and c not in "\r\n\t"})
    if missing:
        raise UserError("PDF 字体暂不支持这些字符，请移除后重试：" + " ".join(missing[:8]), 422)
    base = ParagraphStyle(
        "Body",
        fontName=FONT,
        fontSize=font_size,
        leading=font_size * preset["line_height"],
        textColor=colors.HexColor("#262626"),
        spaceAfter=preset["paragraph_after"],
        wordWrap="CJK",
        alignment=TA_LEFT,
    )
    heading1 = ParagraphStyle(
        "Name",
        parent=base,
        fontName=FONT + "-Bold",
        fontSize=font_size * 2,
        leading=font_size * 2.6,
        spaceAfter=preset["section_after"] * 2,
        keepWithNext=True,
    )
    heading2 = ParagraphStyle(
        "Section",
        parent=base,
        fontName=FONT + "-Bold",
        fontSize=font_size * 1.22,
        leading=font_size * 1.8,
        spaceBefore=preset["section_before"],
        spaceAfter=preset["section_after"],
        borderWidth=0,
        borderPadding=0,
        keepWithNext=True,
    )
    heading3 = ParagraphStyle(
        "Entry",
        parent=base,
        fontName=FONT + "-Bold",
        fontSize=font_size * 1.08,
        leading=font_size * 1.55,
        spaceBefore=preset["entry_before"],
        keepWithNext=True,
    )
    story = []
    heading = None
    list_depth = 0
    counters = []
    for token in markdown.parse(text):
        if token.type == "heading_open":
            heading = token.tag
        elif token.type == "heading_close":
            heading = None
        elif token.type in ("bullet_list_open", "ordered_list_open"):
            list_depth += 1
            counters.append(
                int(token.attrGet("start") or 1) if token.type == "ordered_list_open" else None
            )
        elif token.type in ("bullet_list_close", "ordered_list_close"):
            list_depth -= 1
            counters.pop()
        elif token.type == "inline":
            style = {"h1": heading1, "h2": heading2}.get(heading, heading3 if heading else base)
            prefix = ""
            if list_depth:
                if counters[-1] is None:
                    prefix = "• "
                else:
                    prefix = f"{counters[-1]}. "
                    counters[-1] += 1
                style = ParagraphStyle("List", parent=base, leftIndent=font_size * list_depth)
            story.append(Paragraph(prefix + inline_text(token), style))
        elif token.type in ("fence", "code_block", "html_block"):
            for line in token.content.splitlines():
                story.append(Paragraph(escape(line) or " ", base))
        elif token.type == "hr":
            story.append(Spacer(1, 6))
    if not story:
        raise UserError("请填写可导出的简历文字。", 422)
    output = BytesIO()
    doc = BaseDocTemplate(
        output,
        pagesize=A4,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=margin,
        bottomMargin=margin,
        title="个人简历",
        author="",
        allowSplitting=1,
    )
    if photo_bytes:
        with Image.open(BytesIO(photo_bytes)) as opened:
            cropped = ImageOps.fit(
                opened.convert("RGB"), (300, 400), method=Image.Resampling.LANCZOS
            )
            cropped_bytes = BytesIO()
            cropped.save(cropped_bytes, format="JPEG", quality=90)
        photo = PdfImage(BytesIO(cropped_bytes.getvalue()), width=68, height=91)
        left_width = doc.width - 82
        header_flowables = []
        if isinstance(story[0], Paragraph) and story[0].style.name == "Name":
            # Keep the photo header small enough to stay together on the first page.
            # Any long paragraphs before the first section can flow in the body.
            header_height = 0
            for paragraph in story:
                if not isinstance(paragraph, Paragraph) or paragraph.style.name == "Section":
                    break
                _, height = paragraph.wrap(left_width - 3, doc.height)
                if header_height + height > 91:
                    break
                header_height += height
                header_flowables.append(paragraph)
            del story[: len(header_flowables)]
        left_header = Table(
            [[flowable] for flowable in header_flowables or [Spacer(1, 1)]],
            colWidths=[left_width],
        )
        left_header.setStyle(
            TableStyle(
                [
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                ]
            )
        )
        header = Table([[left_header, photo]], colWidths=[left_width, 82])
        header.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                    ("LINEBELOW", (0, 0), (-1, -1), 0.6, colors.HexColor("#6E6D68")),
                    ("BOX", (1, 0), (1, 0), 0.45, colors.HexColor("#E4E3DD")),
                ]
            )
        )
        header.spaceAfter = 10
        story.insert(0, header)

    def guard_page(canvas, _doc):
        if canvas.getPageNumber() > 1:
            raise OverflowError("Resume exceeds one page")

    frame = Frame(
        margin,
        margin,
        doc.width,
        doc.height,
        leftPadding=0,
        rightPadding=0,
        topPadding=0,
        bottomPadding=0,
    )
    template = PageTemplate(id="resume", frames=[frame])
    if not allow_multiple_pages:
        template.onPage = guard_page
    doc.addPageTemplates(template)

    try:
        doc.build(story)
    except OverflowError as exc:
        raise TooLong() from exc
    except LayoutError as exc:
        if not allow_multiple_pages:
            raise TooLong() from exc
        raise UserError("简历中有一段无法排版，请缩短标题或将长段落拆开后重试。", 422) from exc
    return output.getvalue()
