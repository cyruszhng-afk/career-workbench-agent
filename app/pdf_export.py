"""A fixed A4 resume template; reject overflow instead of silently truncating."""

from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from PIL import Image, ImageOps
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image as PdfImage
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.platypus.doctemplate import LayoutError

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


def resume_pdf(text: str, photo_bytes: bytes | None = None) -> bytes:
    required(text, "简历正文")
    supported = pdfmetrics.getFont(FONT).face.charToGlyph
    missing = sorted({c for c in text if ord(c) not in supported and c not in "\r\n\t"})
    if missing:
        raise UserError("PDF 字体暂不支持这些字符，请移除后重试：" + " ".join(missing[:8]), 422)
    base = ParagraphStyle(
        "Body",
        fontName=FONT,
        fontSize=10,
        leading=16,
        textColor=colors.HexColor("#262626"),
        spaceAfter=5,
        wordWrap="CJK",
        alignment=TA_LEFT,
    )
    heading1 = ParagraphStyle(
        "Name",
        parent=base,
        fontName=FONT + "-Bold",
        fontSize=21,
        leading=28,
        spaceAfter=10,
        keepWithNext=True,
    )
    heading2 = ParagraphStyle(
        "Section",
        parent=base,
        fontName=FONT + "-Bold",
        fontSize=12,
        leading=20,
        spaceBefore=9,
        spaceAfter=5,
        borderWidth=0,
        borderPadding=0,
        keepWithNext=True,
    )
    heading3 = ParagraphStyle(
        "Entry",
        parent=base,
        fontName=FONT + "-Bold",
        fontSize=10.8,
        leading=17,
        spaceBefore=5,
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
                style = ParagraphStyle("List", parent=base, leftIndent=10 * list_depth)
            story.append(Paragraph(prefix + inline_text(token), style))
        elif token.type in ("fence", "code_block", "html_block"):
            for line in token.content.splitlines():
                story.append(Paragraph(escape(line) or " ", base))
        elif token.type == "hr":
            story.append(Spacer(1, 6))
    if not story:
        raise UserError("请填写可导出的简历文字。", 422)
    output = BytesIO()
    doc = SimpleDocTemplate(
        output,
        pagesize=A4,
        leftMargin=42,
        rightMargin=42,
        topMargin=35,
        bottomMargin=35,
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
        header_flowables = []
        if story and isinstance(story[0], Paragraph) and story[0].style.name == "Name":
            header_flowables.append(story.pop(0))
            while story and isinstance(story[0], Paragraph) and story[0].style.name != "Section":
                header_flowables.append(story.pop(0))
        left_width = doc.width - 82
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

    try:
        doc.build(story, onFirstPage=guard_page, onLaterPages=guard_page)
    except (LayoutError, OverflowError) as exc:
        raise TooLong() from exc
    return output.getvalue()
