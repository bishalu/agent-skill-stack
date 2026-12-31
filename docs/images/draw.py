"""Draws the animation in the README: `python3 -I docs/images/draw.py`.

It is an SVG file that moves with CSS, drawn once for each of GitHub's themes. A reader who has turned motion off sees
the last picture, standing still.
"""

from html import escape
from pathlib import Path

HERE = Path(__file__).parent
SANS = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
SECONDS = 14
WIDTH, HEIGHT = 840, 318
# GitHub's own colours, so that the picture sits on the page.
THEMES = {
    "light": {"ink": "#1f2328", "quiet": "#59636e", "line": "#d1d9e0", "card": "#f6f8fa", "claim": "#9a6700",
              "claim_fill": "#fff8c5", "good": "#1a7f37", "good_fill": "#dafbe1"},
    "dark": {"ink": "#f0f6fc", "quiet": "#9198a1", "line": "#3d444d", "card": "#151b23", "claim": "#d29922",
             "claim_fill": "#322605", "good": "#3fb950", "good_fill": "#12331c"},
}
CLAIMED, SORTED = 2.4, 6.4
# The skills whose upstream descriptions say they review code and that Claude may pick by itself, at the pinned commits,
# and what this stack does with each. ARCHITECTURE.md has the reasons, in its conflict matrix.
SKILLS = [
    ("ce-code-review", "Every", "reviews it"),
    ("code-review", "Matt Pocock", "left out, name redirected"),
    ("differential-review", "Trail of Bits", "joins for security changes"),
    ("react-best-practices", "Vercel", "advises on React code"),
    ("web-design-guidelines", "Vercel", "only for a design review"),
    ("second-opinion", "Trail of Bits", "left out"),
    ("review-and-ship", "Cursor", "left out"),
]


def picture(theme: str) -> str:
    colour = THEMES[theme]
    styles: list[str] = []
    shapes: list[str] = []

    def shown(start: float, end: float | None = None) -> str:
        """A class that is visible from start to end, or to the end of the round."""
        name = f"m{len(styles)}"
        stop = SECONDS - 0.5 if end is None else end
        frames = [(0, 0), (start, 0), (start + 0.4, 1), (stop, 1), (stop + 0.4, 0), (SECONDS, 0)]
        steps = "".join(f"{100 * at / SECONDS:.2f}%{{opacity:{value}}}" for at, value in frames)
        still = 1 if end is None else 0
        styles.append(f"@keyframes {name}{{{steps}}}.{name}{{opacity:{still};animation:{name} {SECONDS}s linear infinite}}")
        return name

    def text(x: float, y: float, words: str, fill: str = "ink", weight: int = 400, font: str = SANS, size: float = 14) -> str:
        return (f'<text x="{x}" y="{y}" font-family="{font}" font-size="{size}" font-weight="{weight}" '
                f'fill="{colour[fill]}">{escape(words)}</text>')

    def box(x: float, y: float, w: float, h: float, fill: str, stroke: str) -> str:
        return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{colour[fill]}" '
                f'stroke="{colour[stroke]}"/>')

    def group(css_class: str, *inside: str) -> None:
        shapes.append(f'<g class="{css_class}">{"".join(inside)}</g>')

    group(shown(0.5), box(20, 16, 800, 40, "card", "line"), text(38, 41, "> Review this PR", weight=600, font=MONO))
    group(shown(CLAIMED, SORTED), text(38, 82, "Installed side by side, seven skills say they review code", "claim", 600))
    group(shown(SORTED + 0.4), text(38, 82, "With this stack, one skill reviews it", "good", 600))

    for i, (name, author, now) in enumerate(SKILLS):
        # The one that keeps the job has the first row to itself.
        x, y, w = (20, 96, 800) if i == 0 else (20 + 405 * ((i - 1) % 2), 150 + 54 * ((i - 1) // 2), 395)
        words = text(x + 16, y + 20, name, weight=600, font=MONO, size=13.5)
        shapes.append(box(x, y, w, 46, "card", "line") + words + text(x + 16, y + 37, author, "quiet", size=12))
        group(shown(CLAIMED + 0.12 * i, SORTED), box(x, y, w, 46, "claim_fill", "claim"), words,
              text(x + 16, y + 37, author, "quiet", size=12), text(x + 205, y + 28, "reviews code", "claim", 600, size=13))
        owner = i == 0
        parts = [box(x, y, w, 46, "good_fill", "good"), words, text(x + 16, y + 37, author, "quiet", size=12)] if owner else []
        group(shown(SORTED + 0.4 + (0 if owner else 0.6)), *parts,
              text(x + 205, y + 28, now, "good" if owner else "quiet", 600 if owner else 400, size=13))

    still = "@media (prefers-reduced-motion:reduce){*{animation:none!important}}"
    title = ("Installed side by side, seven skills say they review code. With this stack, ce-code-review does it, and the "
             "others have a narrower job or are left out.")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" role="img"><title>{title}</title>'
            f"<style>{''.join(styles)}{still}</style>\n" + "\n".join(shapes) + "\n</svg>\n")


if __name__ == "__main__":
    for theme in THEMES:
        (HERE / f"review-{theme}.svg").write_text(picture(theme), encoding="utf-8")
