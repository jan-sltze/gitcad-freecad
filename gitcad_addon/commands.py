"""Der Knopf in der Werkzeugleiste."""
import os

import FreeCADGui as Gui

PANEL = "GitCAD_Panel"


class PanelCommand:
    def GetResources(self):
        return {
            "Pixmap": os.path.join(os.path.dirname(__file__), "icon.svg"),
            "MenuText": "GitCAD-Panel anzeigen",
            "ToolTip": "Neue Stände zu GitCAD hochladen",
        }

    def IsActive(self):
        return True

    def Activated(self):
        from gitcad_addon import panel

        panel.show()


def register():
    Gui.addCommand(PANEL, PanelCommand())
