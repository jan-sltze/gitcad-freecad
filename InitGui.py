import FreeCADGui as Gui


class GitCADWorkbench(Gui.Workbench):
    MenuText = "GoodRev"
    ToolTip = "Neue Stände zu GoodRev hochladen"

    def __init__(self):
        # Erst hier importieren: FreeCAD kennt außerhalb der Klasse den Ordner nicht zuverlässig
        import os
        import gitcad_addon

        self.__class__.Icon = os.path.join(os.path.dirname(gitcad_addon.__file__), "icon.svg")

    def Initialize(self):
        from gitcad_addon import commands

        commands.register()
        self.appendToolbar("GoodRev", [commands.PANEL])
        self.appendMenu("GoodRev", [commands.PANEL])

    def Activated(self):
        from gitcad_addon import panel

        panel.show()

    def GetClassName(self):
        return "Gui::PythonWorkbench"


Gui.addWorkbench(GitCADWorkbench())
