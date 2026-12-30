"""Der Knopf in der Werkzeugleiste."""
import os

import FreeCADGui as Gui

from .texts import t

PANEL = "GitCAD_Panel"


class PanelCommand:
    def GetResources(self):
        return {
            "Pixmap": os.path.join(os.path.dirname(__file__), "icon.svg"),
            "MenuText": t("GoodRev-Panel anzeigen"),
            "ToolTip": t("Neue Stände zu GoodRev hochladen"),
        }

    def IsActive(self):
        return True

    def Activated(self):
        from gitcad_addon import panel

        panel.show()


def register():
    Gui.addCommand(PANEL, PanelCommand())
