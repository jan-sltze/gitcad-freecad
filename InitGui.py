import FreeCADGui as Gui


class GitCADWorkbench(Gui.Workbench):
    MenuText = "GoodRev"
    ToolTip = "Upload new revisions to GoodRev"

    def __init__(self):
        # Erst hier importieren: FreeCAD kennt außerhalb der Klasse den Ordner nicht zuverlässig
        import os
        import gitcad_addon
        from gitcad_addon import texts

        self.__class__.Icon = os.path.join(os.path.dirname(gitcad_addon.__file__), "icon.svg")
        texts.use(Gui.getLocale())  # Deutsch, wenn FreeCAD Deutsch spricht, sonst Englisch
        self.__class__.ToolTip = texts.t("Neue Stände zu GoodRev hochladen")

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
