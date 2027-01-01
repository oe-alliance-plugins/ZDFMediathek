from collections import namedtuple
from datetime import datetime, timedelta
from json import loads
from os import makedirs, replace, unlink
from os.path import dirname, exists, isdir, join
from urllib.parse import quote_plus
from xml.etree.ElementTree import ParseError, parse, tostring
from requests import get
from twisted.internet.threads import deferToThread

from enigma import addFont, ePicLoad, eServiceReference, eTimer, getDesktop, gPixmapPtr

from skin import AttributeParser
from Components.ActionMap import ActionMap, HelpableActionMap
from Components.config import ConfigDirectory, ConfigSelection, ConfigSubsection, ConfigYesNo, config
from Components.Label import Label
from Components.Pixmap import Pixmap
from Components.ProgressBar import ProgressBar
from Components.ScrollLabel import ScrollLabel
from Components.Sources.List import List
from Components.Sources.StaticText import StaticText
from Screens.ChoiceBox import ChoiceBox
from Screens.HelpMenu import HelpableScreen
from Screens.InfoBar import MoviePlayer
from Screens.InfoBarGenerics import setResumePoint
from Screens.LocationBox import MovieLocationBox
from Screens.MessageBox import MessageBox
from Screens.Screen import Screen
from Screens.Setup import Setup
from Screens.VirtualKeyBoard import VirtualKeyBoard
from Tools.Downloader import downloadWithProgress
from Tools.Notifications import AddPopup

from . import PLUGINPATH, __version__

config.plugins.ZDF = ConfigSubsection()
config.plugins.ZDF.savetopath = ConfigDirectory(default="/media/hdd/movie/")
config.plugins.ZDF.SaveResumePoint = ConfigYesNo(default=False)
config.plugins.ZDF.UT_DL = ConfigYesNo(default=False)
config.plugins.ZDF.COVER_DL = ConfigYesNo(default=False)
config.plugins.ZDF.SkinColor = ConfigSelection(default="default,#050a1232,#1502050e,#05192d7c", choices=[  # Screen of skin.xml, colors of the background, the panels and the scroll bars.
	("default,#1a104485,#3D104485,#1aC0C0C0", "Trans-BrightBlue"),
	("default,#050a1232,#1502050e,#05192d7c", "Trans-DarkBlue"),
	("default,#05000000,#15000000,#606060", "Trans-BlackGray"),
	("default,#05000000,#15000000,#ffff00", "Trans-BlackYellow"),
	("default,#1a746962,#1502050e,#1a746962", "Trans-BrownBlue"),
	("MiniTV,#104485,#0c366a,#C0C0C0", "BrightBlue MiniTV"),
	("MiniTV,#0a1232,#02050e,#192d7c", "DarkBlue MiniTV"),
	("MiniTV,#000000,#080808,#606060", "BlackGray MiniTV"),
	("MiniTV,#000000,#080808,#ffff00", "BlackYellow MiniTV"),
	("MiniTV,#746962,#02050e,#746962", "BrownBlue MiniTV")
])

# The skin shows the fields 1 (title) and 5 (duration) in the list.
Entry = namedtuple("Entry", ("action", "title", "target", "plot", "image", "duration"))
Stream = namedtuple("Stream", ("label", "url", "fileName"))


class ZDFSkin:
	"""Reads the screens of skin.xml. They are made for 1280x720, enigma2 scales them to the resolution of the GUI."""

	def __init__(self):
		font = "/usr/share/fonts/LiberationSans-Regular.ttf"
		addFont(font if exists(font) else "/usr/share/fonts/nmsbd.ttf", "SRegular", 100, False)

	def image(self, name):
		return join(PLUGINPATH, "img", name)

	def read(self, name=None):
		screen, background, panel, line = config.plugins.ZDF.SkinColor.value.split(",")
		height = getDesktop(0).size().height()  # Asked every time, the resolution can change while enigma2 runs.
		width = 1540 if height > 1080 else 1155 if height > 720 else 770  # Enigma2 does not scale the picture of the selection.
		try:
			skin = tostring(parse(join(PLUGINPATH, "skin.xml")).getroot().find(f"screen[@name='{name or screen}']"), encoding="unicode").strip()
		except (OSError, ParseError) as error:
			print(f"[ZDFMediathek] skin: {error}")
			return ""
		if not hasattr(AttributeParser, "scrollbarForegroundColor"):  # OpenViX only knows the old names.
			skin = skin.replace("scrollbarForegroundColor", "scrollbarSliderForegroundColor").replace("valueFont", "secondfont")
		for key, value in (("{background}", background), ("{panel}", panel), ("{line}", line), ("{selection}", self.image(f"sel_{width}.png")), ("{logo}", join(PLUGINPATH, "plugin.png"))):
			skin = skin.replace(key, value)
		return skin


class ZDFApi:
	"""Requests to the ZDF. Everything that loads runs in a thread, so nothing in here may touch the GUI."""

	URL = "https://zdf-prod-futura.zdf.de/mediathekV2/"
	USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:162.0) Gecko/20100101 Firefox/162.0"
	QUALITIES = ("uhd", "fhd", "hd", "veryhigh", "high", "med", "low", "auto")  # The best one first.
	BETTER_FILES = (("1628k_p13v", "3360k_p36v"), ("808k_p11v", "2360k_p35v"), ("508k_p9v", "808k_p11v"))  # Not listed by the API, but on the server.

	def fetch(self, url):
		response = get(url, timeout=10, headers={"User-Agent": self.USER_AGENT})
		response.raise_for_status()
		return response.content

	def loadPage(self, url):
		page = loads(self.fetch(url))
		if not isinstance(page, dict):
			raise ValueError("unexpected answer")
		entries = []
		stage = self.teaserEntries(page.get("stage"))
		if stage:
			entries.append(Entry("list", "Highlights", stage, "", stage[0].image, ""))
		clusters = page.get("cluster") or page.get("epgCluster") or page.get("broadcastCluster") or []
		if not clusters:
			entries.extend(self.teaserEntries(page.get("results")))
		for cluster in clusters:
			teasers = self.teaserEntries(cluster.get("teaser"))
			name = cluster.get("name")
			if cluster.get("liveStream") and name:
				entries.append(Entry("live", name, "", "", self.coverUrl((cluster.get("teaser") or [{}])[0]), ""))
			elif teasers and name:
				entries.append(Entry("list", name, teasers, "", teasers[0].image, ""))  # With its content, so it is not loaded again.
			else:
				entries.extend(teasers)
		if entries and page.get("nextPageUrl"):
			entries.append(Entry("page", "Nächste Seite", page["nextPageUrl"], "", zdfSkin.image("nextpage.png"), ""))
		return entries

	def teaserEntries(self, teasers):
		return [self.teaserEntry(x) for x in teasers or [] if x.get("url") and x.get("type") != "externalUrl" and x.get("currentVideoType") not in ("novideo", "live")]

	def teaserEntry(self, teaser):
		title = teaser.get("titel") or ""
		if teaser.get("seasonNumber"):
			episode = f"{teaser.get('headline') or ''} - S{teaser['seasonNumber']}E{teaser.get('episodeNumber') or 0}"
			title = episode if not title or "Episode" in title else f"{episode} - {title}"
		length = str(teaser.get("length"))
		duration = str(timedelta(seconds=int(length))) if length.isdigit() else ""
		return Entry("play" if teaser.get("type") == "video" else "page", title, teaser["url"], self.description(teaser), self.coverUrl(teaser), duration)

	def coverUrl(self, teaser):
		images = teaser.get("teaserBild") or {}
		image = images.get("768") or images.get("384") or images.get("380") or {}
		return image.get("url") or ""

	def description(self, teaser):
		attributes = teaser.get("contentAttributes") or {}
		options = (teaser.get("streamingOptions") or {}).get("attrs") or {}
		fsk = teaser.get("fsk") or "none"
		facts = [teaser.get("channel")]
		facts += [(attributes.get(x) or {}).get("title") for x in ("editorialDate", "productionYear")]
		facts += [x.upper() for x in ("uhd", "ut", "ad", "dgs") if (options.get(x) or {}).get("enabled") is True]
		facts.append("" if fsk == "none" else fsk.upper())
		short, long = teaser.get("beschreibung"), teaser.get("textLong")
		region = {"de": "in Deutschland", "dach": "in Deutschland, Österreich, Schweiz"}.get(teaser.get("geoLocation"))
		available = [
			f"Gesendet am {teaser['visibleFrom']}" if teaser.get("visibleFrom") else "",
			f"Verfügbar bis {teaser['timetolive']}" if teaser.get("timetolive") else "",
			f"Verfügbar {region}" if region else ""
		]
		parts = (" ".join(x for x in facts if x), short if short != long else "", long, "\n".join(x for x in available if x), teaser.get("brandTitle"))
		return "\n\n".join(x for x in parts if x)

	def loadVideo(self, url):
		"""Returns the streams and the address of the subtitles, None for the streams if the video is blocked until 10 p.m."""
		data = self.fetch(url)
		if b'fskCheck":true' in data:
			return None, ""
		document = loads(data).get("document") or {}
		subtitles = [x["uri"] for x in document.get("captions") or [] if x.get("format") == "webvtt" and x.get("uri")]
		formats = [x for x in document.get("formitaeten") or [] if x.get("url")]
		formats.sort(key=lambda x: self.QUALITIES.index(x.get("quality")) if x.get("quality") in self.QUALITIES else len(self.QUALITIES))
		streams = {}
		for item in formats:
			address = item["url"]
			isHls = ".m3u8" in address
			if not isHls:
				for old, new in self.BETTER_FILES:
					if old in address:
						address = address.replace(old, new)
						break
			quality = (item.get("quality") or "").upper()
			language = (item.get("language") or "").upper()
			description = "(AD)" if item.get("class") == "ad" else ""
			label = " ".join(x for x in (quality, "(M3U8)" if isHls else "(MP4)", language, description) if x)
			fileName = "" if isHls else f"{f' ({language})' if language else ''}{description}{f'({quality})' if quality else ''}"
			streams.setdefault(label, Stream(label, address, fileName))  # The API lists the same file on several servers.
		return list(streams.values()), subtitles[0] if subtitles else ""


class ZDFDownload:
	"""The running download. It goes on when the plugin is closed, so there is one instance for all screens."""

	def __init__(self):
		self.screen = None  # The open plugin.
		self.downloader = None
		self.fileName = ""
		self.extras = ()

	def start(self, url, fileName, extras):
		self.fileName = fileName
		self.extras = extras
		self.downloader = downloadWithProgress(url, fileName)
		if hasattr(self.downloader, "setAgent"):
			self.downloader.setAgent(zdfApi.USER_AGENT)
		self.downloader.addProgress(self.progress)
		self.downloader.addEnd(self.finished)
		self.downloader.addError(self.failed)
		self.downloader.start()

	def stop(self):
		downloader = self.downloader
		if downloader:  # It can end while the user is asked.
			self.ended()
			downloader.stop()
			self.removeFile()

	def removeFile(self):
		if exists(self.fileName):
			unlink(self.fileName)

	def progress(self, received, total):
		if self.screen and self.downloader:
			self.screen.showProgress(received, total)

	def finished(self, *_args):
		if self.downloader:
			self.ended()
			if self.extras:
				deferToThread(self.saveExtras, self.extras)
			self.showMessage(f"Download erfolgreich:\n{self.fileName}", MessageBox.TYPE_INFO)

	def failed(self, error, *_args):
		if self.downloader:
			self.ended()
			self.removeFile()
			self.showMessage(f"Download fehlgeschlagen:\n{error}", MessageBox.TYPE_ERROR)

	def ended(self):
		self.downloader = None
		if self.screen:
			self.screen.hideProgress()

	def saveExtras(self, extras):
		for url, fileName in extras:
			try:
				data = zdfApi.fetch(url)
				with open(fileName, "wb") as file:
					file.write(data)
			except OSError as error:  # Also the base class of the errors of requests.
				print(f"[ZDFMediathek] {fileName}: {error}")

	def showMessage(self, text, messageType):
		if self.screen and self.screen.execing:
			self.screen.showMessage(text, messageType, timeout=5)
		else:  # The plugin is closed or another screen is open.
			AddPopup(text, messageType, 5)


zdfSkin = ZDFSkin()
zdfApi = ZDFApi()
zdfDownload = ZDFDownload()


class ZDFMediathek(Screen, HelpableScreen):
	"""For skinners: the sources "Title", "movielist", "key_red", "key_green", "key_yellow", "key_blue", "key_menu", "key_info", the widgets "cover", "handlung", "progress", "DownloadLabel"."""

	COVER_FILE = "/tmp/cover/bild.jpg"  # Fixed path, LCD4linux shows this file during playback.

	# Class attributes, so they are still there when an answer comes after the screen was closed.
	request = None
	coverRequest = None

	def __init__(self, session):
		Screen.__init__(self, session)
		HelpableScreen.__init__(self)
		self.skin = zdfSkin.read()
		self["movielist"] = List()
		self["cover"] = Pixmap()
		self["handlung"] = ScrollLabel()
		self["DownloadLabel"] = Label()
		self["progress"] = ProgressBar()
		self["key_red"] = StaticText("Beenden")
		self["key_green"] = StaticText("Download")
		self["key_yellow"] = StaticText("Suche")
		self["key_blue"] = StaticText("Startseite")
		self["key_menu"] = StaticText("MENU")
		self["key_info"] = StaticText("INFO")
		self["actions"] = HelpableActionMap(self, ["OkCancelActions", "ColorActions", "DirectionActions", "ChannelSelectBaseActions", "MenuActions", "InfoActions"], {
			"ok": (self.ok, "Eintrag öffnen oder abspielen"),
			"cancel": (self.back, "Zurück"),
			"red": (self.close, "Beenden"),
			"green": (self.download, "Download starten oder abbrechen"),
			"yellow": (self.askSearch, "Suche"),
			"blue": (self.home, "Startseite"),
			"menu": (self.openSetup, "Einstellungen"),
			"info": (self.openAbout, "Über das Plugin"),
			"up": (self["movielist"].up, "Eine Zeile nach oben"),
			"down": (self["movielist"].down, "Eine Zeile nach unten"),
			"left": (self["movielist"].pageUp, "Eine Seite nach oben"),
			"right": (self["movielist"].pageDown, "Eine Seite nach unten"),
			"nextBouquet": (self["handlung"].pageUp, "Beschreibung: Seite nach oben"),
			"prevBouquet": (self["handlung"].pageDown, "Beschreibung: Seite nach unten")
		}, prio=-1)
		self.history = []
		self.coverTimer = eTimer()
		self.coverTimer.callback.append(self.loadCover)
		self["movielist"].onSelectionChanged.append(self.selectionChanged)
		self.onLayoutFinish.append(self.layoutFinished)
		self.onClose.append(self.closed)

	def layoutFinished(self):
		zdfDownload.screen = self
		if not zdfDownload.downloader:
			self.hideProgress()
		self.showTitle()
		self.home()

	def closed(self):
		zdfDownload.screen = None
		self.request = None
		self.coverRequest = None
		self.coverTimer.stop()
		if exists(self.COVER_FILE):
			unlink(self.COVER_FILE)

	# Requests

	def load(self, function, url, callback):
		self.request = request = object()
		self.showTitle()
		deferred = deferToThread(function, url)
		deferred.addCallbacks(self.loaded, self.loadFailed, callbackArgs=(request, callback), errbackArgs=(request,))
		deferred.addErrback(self.logFailure)

	def endRequest(self, request):
		"""Returns if the answer is still wanted: not cancelled, not replaced, no other screen opened."""
		current = request is self.request
		if current:
			self.request = None
			self.showTitle()
		return current and self.execing

	def loaded(self, result, request, callback):
		if self.endRequest(request):
			callback(result)

	def loadFailed(self, failure, request):
		self.logFailure(failure)
		if self.endRequest(request):
			self.showMessage("Die Seite konnte nicht geladen werden. Bitte versuchen Sie es später erneut.", MessageBox.TYPE_ERROR)

	def logFailure(self, failure):
		print(f"[ZDFMediathek] {failure.getErrorMessage()}")

	def showTitle(self):
		self.setTitle(f"ZDF Mediathek {__version__}{' - Lädt ...' if self.request else ''}")

	def showMessage(self, text, messageType=MessageBox.TYPE_INFO, timeout=-1):
		self.session.open(MessageBox, text, messageType, timeout=timeout)

	# Lists

	def home(self):
		self.request = None
		self.showTitle()
		self.history = []
		self.setEntries([
			Entry("page", "ZDF Mediathek - Start", f"{zdfApi.URL}start-page", "", zdfSkin.image("home.png"), ""),
			Entry("page", "ZDF Info", f"{zdfApi.URL}document/zdf-info-100", "", zdfSkin.image("home.png"), ""),
			Entry("page", "ZDF tivi", f"{zdfApi.URL}document/zdftivi-fuer-kinder-100", "", zdfSkin.image("home.png"), ""),
			Entry("page", "Rubriken", f"{zdfApi.URL}categories-overview", "", zdfSkin.image("endecken.png"), ""),
			Entry("page", "Sendungen A - Z", f"{zdfApi.URL}document/sendungen-100", "", zdfSkin.image("az.png"), ""),
			Entry("list", "Sendung verpasst", self.missedDays(), "", zdfSkin.image("programm.png"), ""),
			Entry("search", "Suche", "", "", zdfSkin.image("suche.png"), "")
		])

	def missedDays(self):
		days = [datetime.now() - timedelta(days=x) for x in range(7)]
		return [Entry("page", x.strftime("%d-%m-%Y"), f"{zdfApi.URL}broadcast-missed/{x.strftime('%Y-%m-%d')}", "", zdfSkin.image("programm.png"), "") for x in days]

	def setEntries(self, entries, index=0):
		self["movielist"].setList(entries)
		self["movielist"].setIndex(index)
		self.selectionChanged()

	def openList(self, entries):
		if entries:
			self.history.append((self["movielist"].getList(), self["movielist"].getIndex()))
			self.setEntries(entries)
		else:
			self.showMessage("Kein Eintrag vorhanden")

	def ok(self):
		entry = self["movielist"].getCurrent()
		if entry:
			if entry.action == "page":
				self.load(zdfApi.loadPage, entry.target, self.openList)
			elif entry.action == "list":
				self.openList(entry.target)
			elif entry.action == "play":
				self.load(zdfApi.loadVideo, entry.target, lambda x: self.chooseStream(entry, x, self.play))
			elif entry.action == "search":
				self.askSearch()
			else:
				self.showMessage("Achtung! Livestreams werden in der aktuellen Version noch nicht unterstützt.")

	def back(self):
		if self.request:
			self.request = None
			self.showTitle()
		elif self.history:
			self.setEntries(*self.history.pop())
		else:
			self.close()

	def askSearch(self):
		def entered(text):
			if text:
				self.load(zdfApi.loadPage, f"{zdfApi.URL}search?q={quote_plus(text)}", self.openList)

		self.session.openWithCallback(entered, VirtualKeyBoard, title="ZDF Mediathek Suche")

	# Playback and download

	def chooseStream(self, entry, video, callback):
		def selected(answer):
			if answer:
				callback(entry, answer[1], subtitles)

		streams, subtitles = video
		if streams is None:
			self.showMessage("Das Video ist nicht für Kinder und Jugendliche geeignet und ist erst ab 22 Uhr verfügbar.")
			return
		if callback == self.startDownload:
			streams = [x for x in streams if x.fileName]
		if len(streams) > 1:
			self.session.openWithCallback(selected, ChoiceBox, title="Qualität wählen", list=[(x.label, x) for x in streams])
		elif streams:
			callback(entry, streams[0], subtitles)
		else:
			self.showMessage("Der Beitrag ist zurzeit nicht verfügbar. Bitte versuchen Sie es später erneut.")

	def play(self, entry, stream, _subtitles):
		service = eServiceReference(4097, 0, stream.url)
		service.setName(entry.title)
		self.session.open(MoviePlayer2, service)

	def download(self):
		def stopAnswered(answer):
			if answer:
				zdfDownload.stop()

		entry = self["movielist"].getCurrent()
		if zdfDownload.downloader:
			self.session.openWithCallback(stopAnswered, MessageBox, "Möchten Sie den Download abbrechen?", MessageBox.TYPE_YESNO)
		elif entry and entry.action == "play":
			self.load(zdfApi.loadVideo, entry.target, lambda x: self.chooseStream(entry, x, self.startDownload))
		else:
			self.showMessage("Bitte wählen Sie zuerst ein Video aus.")

	def startDownload(self, entry, stream, subtitles):
		folder = config.plugins.ZDF.savetopath.value
		title = "".join(x for x in entry.title if x not in '\\/":*?<>|')
		baseName = join(folder, f"{title}{stream.fileName}")
		if not isdir(folder):
			self.showMessage(f"Das Download-Verzeichnis ist nicht vorhanden:\n{folder}", MessageBox.TYPE_ERROR)
		elif exists(f"{baseName}.mp4"):
			self.showMessage("Datei ist schon vorhanden")
		else:
			extras = []
			if config.plugins.ZDF.COVER_DL.value and entry.image:
				extras.append((entry.image, f"{baseName}.jpg"))
			if config.plugins.ZDF.UT_DL.value and subtitles:
				extras.append((subtitles, f"{baseName}.srt"))
			self.showProgress(0, 0)
			zdfDownload.start(stream.url, f"{baseName}.mp4", extras)

	def showProgress(self, received, total):
		text = f"{received // 1048576} MB"
		if total > 0:
			text = f"{text} / {total // 1048576} MB"
			self["progress"].setValue(100 * received // total)
		else:  # The size is not known.
			self["progress"].setValue(0)
		self["DownloadLabel"].setText(text)
		self["progress"].show()
		self["DownloadLabel"].show()

	def hideProgress(self):
		self["progress"].hide()
		self["DownloadLabel"].hide()

	# Description and cover

	def selectionChanged(self):
		entry = self["movielist"].getCurrent()
		self["handlung"].setText(entry.plot if entry else "")
		self.coverRequest = None
		self.coverTimer.stop()
		if entry and entry.image.startswith("http"):
			self.coverTimer.start(200, True)  # Not for every entry while scrolling.
		else:
			self.showCover(entry.image if entry and entry.image else zdfSkin.image("nocover.png"))

	def loadCover(self):
		entry = self["movielist"].getCurrent()
		if entry:
			self.coverRequest = request = object()
			deferred = deferToThread(zdfApi.fetch, entry.image)
			deferred.addCallback(self.coverLoaded, request)
			deferred.addErrback(self.logFailure)

	def coverLoaded(self, data, request):
		if request is self.coverRequest:  # The selection can change and the screen can be closed while loading.
			makedirs(dirname(self.COVER_FILE), exist_ok=True)
			tempFile = f"{self.COVER_FILE}.tmp"
			with open(tempFile, "wb") as file:
				file.write(data)
			replace(tempFile, self.COVER_FILE)  # In one step, so LCD4linux never reads a part of the picture.
			self.showCover(self.COVER_FILE)

	def showCover(self, fileName):
		cover = self["cover"].instance
		if cover:
			size = cover.size()
			loader = ePicLoad()
			loader.setPara((size.width(), size.height(), 1, 1, False, 1, "#FF000000"))
			cover.setPixmap(gPixmapPtr())
			if loader.startDecode(fileName, 0, 0, False) == 0:
				picture = loader.getData()
				if picture is not None:
					cover.setPixmap(picture)
					self["cover"].show()

	# Other screens

	def openSetup(self):
		def closed(*_args):
			if look != config.plugins.ZDF.SkinColor.value:
				self.close(True)  # plugin.py opens the plugin again with the new skin.

		look = config.plugins.ZDF.SkinColor.value
		self.session.openWithCallback(closed, ZDFConfigScreen)

	def openAbout(self):
		self.session.open(ZDFAbout)


class MoviePlayer2(MoviePlayer):
	def __init__(self, session, service):
		MoviePlayer.__init__(self, session, service)
		self.skinName = "MoviePlayer"
		self.fromMovieSelection = False  # Leave the playlist and the last movie of the movie list alone.

	def up(self):
		pass  # Would open the movie list.

	def down(self):
		pass  # Would open the movie list.

	def leavePlayer(self):
		if config.plugins.ZDF.SaveResumePoint.value:
			setResumePoint(self.session)
		self.close()

	def leavePlayerOnExit(self):
		self.leavePlayer()

	def doEofInternal(self, playing):
		if playing and self.execing:
			self.close()


class ZDFConfigScreen(Setup):
	"""The entries come from setup.xml, the look from skin.xml. For skinners: the same widgets as in "Setup"."""

	def __init__(self, session):
		Setup.__init__(self, session, "zdfmediathek", "Extensions/ZDFMediathek")
		self.skin = zdfSkin.read("setup")
		self.skinName = ["ZDFConfigScreen"]  # Without "Setup", otherwise the screen of the image is used.

	def keySelect(self):
		def selected(folder):
			if folder:
				config.plugins.ZDF.savetopath.value = join(folder, "")
				self["config"].invalidateCurrent()

		if self.getCurrentItem() == config.plugins.ZDF.savetopath:
			self.session.openWithCallback(selected, MovieLocationBox, "Download-Verzeichnis wählen", config.plugins.ZDF.savetopath.value)
		else:
			Setup.keySelect(self)


class ZDFAbout(Screen):
	"""For skinners: the sources "Title" and "key_red", the widgets "names" and "values"."""

	def __init__(self, session):
		Screen.__init__(self, session)
		self.skin = zdfSkin.read("about")
		self.setTitle("Über ZDF Mediathek")
		lines = (
			("Version", __version__),
			("Lizenz", "GPLv3"),
			("Autor", "CommanderData"),
			("Mitwirkende", "atvcaptain, jbleyel, Masta2002, mike-99, Mr.Servo"),
			("Inhalte", "zdf.de"),
			("Bild für LCD", ZDFMediathek.COVER_FILE),
			("Quellcode", "github.com/oe-alliance-plugins/ZDFMediathek")
		)
		self["names"] = Label("\n".join(x[0] for x in lines))
		self["values"] = Label("\n".join(x[1] for x in lines))
		self["key_red"] = StaticText("Schließen")
		self["actions"] = ActionMap(["OkCancelActions", "ColorActions"], {
			"ok": self.close,
			"cancel": self.close,
			"red": self.close
		}, prio=-1)
