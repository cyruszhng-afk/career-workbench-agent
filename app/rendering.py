from markdown_it import MarkdownIt

# Disable raw HTML and images: preview is text-only and does not fetch external assets.
markdown = MarkdownIt("commonmark", {"html": False, "breaks": True}).disable("image")


def render_markdown(text: str):
    return markdown.render(text)
