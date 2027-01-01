# Loaded at the start of enigma2: only the menu entry. zdf.py is loaded when the plugin is opened.
from Plugins.Plugin import PluginDescriptor


def main(session, **kwargs):
	from .zdf import ZDFMediathek  # Only loaded when needed.

	def closed(reopen=False):
		if reopen:  # With another skin.
			session.openWithCallback(closed, ZDFMediathek)

	session.openWithCallback(closed, ZDFMediathek)


def Plugins(**kwargs):
	return PluginDescriptor(name="ZDF Mediathek", description="Zugriff auf die ZDF-Mediathek", where=[PluginDescriptor.WHERE_EXTENSIONSMENU, PluginDescriptor.WHERE_PLUGINMENU], icon="plugin.png", needsRestart=False, fnc=main)
