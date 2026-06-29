"""
docs/scripts/generate_architecture_diagram.py
-------------------------------------------------
One-off script to render docs/architecture.png using matplotlib.
Not part of the runtime system -- run manually if the diagram needs
regenerating after an architecture change.

Run from the project root:
    python docs/scripts/generate_architecture_diagram.py
"""

import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch
from pathlib import Path

OUTPUT_PATH = Path(__file__).resolve().parent.parent / "architecture.png"

fig, ax = plt.subplots(figsize=(10, 13))
ax.set_xlim(0, 10)
ax.set_ylim(0, 13)
ax.axis("off")

COLORS = {
    "gray": "#D3D1C7",
    "purple": "#CECBF6",
    "teal": "#9FE1CB",
    "coral": "#F5C4B3",
    "amber": "#FAC775",
}
TEXT_DARK = "#2C2C2A"


def box(x, y, w, h, title, subtitle, color):
    rect = FancyBboxPatch(
        (x, y), w, h,
        boxstyle="round,pad=0.02,rounding_size=0.08",
        linewidth=1, edgecolor="#5F5E5A", facecolor=color, zorder=2,
    )
    ax.add_patch(rect)
    ax.text(x + w / 2, y + h * 0.62, title, ha="center", va="center",
             fontsize=11, fontweight="bold", color=TEXT_DARK, zorder=3)
    ax.text(x + w / 2, y + h * 0.3, subtitle, ha="center", va="center",
             fontsize=8.5, color=TEXT_DARK, zorder=3)


def arrow(x1, y1, x2, y2):
    arr = FancyArrowPatch(
        (x1, y1), (x2, y2),
        arrowstyle="-|>", mutation_scale=14,
        linewidth=1.3, color="#5F5E5A", zorder=1,
    )
    ax.add_patch(arr)


box(3.0, 11.8, 4.0, 0.9, "Banking simulator", "Generates activity logs", COLORS["gray"])
arrow(5.0, 11.8, 5.0, 11.1)

box(3.0, 10.2, 4.0, 0.9, "SQLite: logs table", "Raw events, unprocessed", COLORS["gray"])
arrow(5.0, 10.2, 5.0, 9.5)

box(2.6, 8.6, 4.8, 0.9, "Stream processor", "Reads one event at a time", COLORS["purple"])
arrow(5.0, 8.6, 5.0, 7.9)

box(0.8, 7.0, 3.6, 0.9, "Behavior tracker", "Deviation score, 0-100", COLORS["teal"])
box(5.6, 7.0, 3.6, 0.9, "Isolation Forest", "ML anomaly score, 0-100", COLORS["teal"])
arrow(2.6, 7.0, 4.6, 6.0)
ax.plot([7.4, 7.4, 4.8], [7.0, 6.0, 6.0], color="#5F5E5A", linewidth=1.3, zorder=1)
arrow(4.85, 6.0, 4.8, 6.0)

box(2.6, 5.0, 4.8, 0.9, "Risk engine", "Composite score + business rules", COLORS["coral"])
arrow(5.0, 5.0, 5.0, 4.3)

box(0.3, 3.3, 2.9, 0.9, "results.csv", "All scored events", COLORS["gray"])
box(3.55, 3.3, 2.9, 0.9, "Email alerts", "High / Critical only", COLORS["amber"])
box(6.8, 3.3, 2.9, 0.9, "Live dashboard", "Streamlit, read-only", COLORS["gray"])

ax.plot([5.0, 5.0, 1.75], [4.3, 3.85, 3.85], color="#5F5E5A", linewidth=1.3, zorder=1)
arrow(1.8, 3.85, 1.75, 4.2)
arrow(5.0, 4.3, 5.0, 4.2)
ax.plot([5.0, 5.0, 8.25], [4.3, 3.85, 3.85], color="#5F5E5A", linewidth=1.3, zorder=1)
arrow(8.2, 3.85, 8.25, 4.2)

ax.text(0.3, 2.1,
        "Behavior tracker reads/writes storage/user_profiles.json (per-employee baseline) on every event.",
        fontsize=8, color="#5F5E5A")
ax.text(0.3, 1.75,
        "Isolation Forest and feature encoder are trained once and loaded from storage/model.pkl + encoder.pkl.",
        fontsize=8, color="#5F5E5A")
ax.text(0.3, 1.4,
        "Alerts.csv logs every High/Critical event regardless of whether the email send succeeds.",
        fontsize=8, color="#5F5E5A")

ax.set_title("UBA System Architecture", fontsize=14, fontweight="bold", color=TEXT_DARK, pad=20)

plt.tight_layout()
plt.savefig(OUTPUT_PATH, dpi=150, bbox_inches="tight")
print(f"Saved {OUTPUT_PATH}")
