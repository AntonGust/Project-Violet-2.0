"""Three reproduction variants for the menu-duplication bug.

Run each with:  python _menu_repro.py 1
                python _menu_repro.py 2
                python _menu_repro.py 3

Press Down-arrow several times in each, then look for duplicated items.

1. Plain questionary.select, no style, default pointer  (» character)
2. ASCII-only pointer '>' and no custom style
3. Same 7 items and MENU_STYLE as main_menu.py
"""
import sys
import questionary

items = [
    "Start New Experiment",
    "Demo Mode",
    "Spin Up Honeypots (pentest mode)",
    "Settings",
    "Prepare Experiment Data",
    "Run Purple Analysis",
    "Exit",
]

variant = sys.argv[1] if len(sys.argv) > 1 else "1"

if variant == "1":
    print("Variant 1: plain questionary, default » pointer, NO custom style")
    ans = questionary.select("What would you like to do?", choices=items).ask()
elif variant == "2":
    print("Variant 2: ASCII '>' pointer, NO custom style")
    ans = questionary.select("What would you like to do?", choices=items, pointer="> ").ask()
elif variant == "3":
    print("Variant 3: replica of main_menu.py (MENU_STYLE + default pointer)")
    style = questionary.Style([
        ("question", "bold"),
        ("pointer", "fg:cyan bold"),
        ("highlighted", "fg:cyan bold"),
    ])
    ans = questionary.select("What would you like to do?", choices=items, style=style).ask()
else:
    print("usage: python _menu_repro.py [1|2|3]"); sys.exit(1)

print("Selected:", ans)
