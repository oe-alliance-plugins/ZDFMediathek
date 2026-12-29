from datetime import datetime, timedelta
from json import loads
from os import path, unlink
from os.path import join
from tempfile import NamedTemporaryFile
from urllib.parse import quote_plus
from xml.etree import ElementTree as Et
from requests import get
from twisted.internet.threads import deferToThread

from enigma import addFont, ePicLoad, eServiceReference, gPixmapPtr, getDesktop

from Components.ActionMap import ActionMap
from Components.config import ConfigDirectory, ConfigSelection, ConfigSubsection, ConfigYesNo, config
from Components.FileList import FileList
from Components.Pixmap import Pixmap
from Components.ProgressBar import ProgressBar
from Components.ScrollLabel import ScrollLabel
from Components.Sources.List import List
from Components.Sources.StaticText import StaticText
from Screens.ChoiceBox import ChoiceBox
from Screens.InfoBar import MoviePlayer
from Screens.InfoBarGenerics import setResumePoint
from Screens.MessageBox import MessageBox
from Screens.Screen import Screen
from Screens.Setup import Setup
from Screens.VirtualKeyBoard import VirtualKeyBoard
from Tools.Downloader import downloadWithProgress


config.plugins.ZDF = ConfigSubsection()
config.plugins.ZDF.savetopath = ConfigDirectory(default="/media/hdd/movie/")
config.plugins.ZDF.SaveResumePoint = ConfigYesNo(default=False)
config.plugins.ZDF.UT_DL = ConfigYesNo(default=False)
config.plugins.ZDF.COVER_DL = ConfigYesNo(default=False)
PLUGINPATH = "/usr/lib/enigma2/python/Plugins/Extensions/ZDFMediathek/"
FHD = getDesktop(0).size().height() > 720
SKINFILE = PLUGINPATH + "skin_FHD.xml" if FHD else PLUGINPATH + "skin_HD.xml"
FONT = "/usr/share/fonts/LiberationSans-Regular.ttf"
if not path.exists(FONT):
	FONT = "/usr/share/fonts/nmsbd.ttf"
addFont(FONT, "SRegular", 100, False)
API_URL = "https://zdf-prod-futura.zdf.de/mediathekV2/"
ColorList = [("default,#1a104485,#3D104485,#1aC0C0C0", "Trans-BrightBlue"), ("default,#050a1232,#1502050e,#05192d7c", "Trans-DarkBlue"), ("default,#05000000,#15000000,#606060", "Trans-BlackGray"), ("default,#05000000,#15000000,#ffff00", "Trans-BlackYellow"), ("default,#1a746962,#1502050e,#1a746962", "Trans-BrownBlue"), ("MiniTV,#104485,#0c366a,#C0C0C0", "BrightBlue MiniTV"), ("MiniTV,#0a1232,#02050e,#192d7c", "DarkBlue MiniTV"), ("MiniTV,#000000,#080808,#606060", "BlackGray MiniTV"), ("MiniTV,#000000,#080808,#ffff00", "BlackYellow MiniTV"), ("MiniTV,#746962,#02050e,#746962", "BrownBlue MiniTV")]
config.plugins.ZDF.SkinColor = ConfigSelection(default="default,#050a1232,#1502050e,#05192d7c", choices=ColorList)


def ensure_str(s):
	if isinstance(s, bytes):
		return s.decode("utf-8")
	return s


def readskin():
	cf = config.plugins.ZDF.SkinColor.value.split(",")
	skin = ""
	try:
		with open(SKINFILE) as f:
			root = Et.parse(f).getroot()
		for element in root:
			if element.tag == "screen" and element.attrib["name"] == cf[0]:
				skin = ensure_str(Et.tostring(element))
	except (OSError, Et.ParseError):
		return ""
	return skin.strip().replace("{col1}", cf[1]).replace("{col2}", cf[2]).replace("{col3}", cf[3]).replace("{picpath}", PLUGINPATH + "img/")


def geturl(url):
	try:
		response = get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:102.0) Gecko/20100101 Firefox/102.0"})
		return response.content
	except Exception:
		return b""


def ImageUrl(img):
	img = img.get("teaserBild", {})
	return img.get("384").get("url", "") if img.get("384") else img.get("380", {}).get("url", "")


class ZDFMediathek(Screen):
	def __init__(self, session):
		self.skin = readskin()
		Screen.__init__(self, session)
		self["actions"] = ActionMap(["OkCancelActions", "ColorActions", "DirectionActions", "ChannelSelectBaseActions", "MenuActions"], {"menu": self.ZDFSetup, "green": self.Download, "red": self.close, "blue": self.Home, "up": self.up, "down": self.down, "left": self.left, "right": self.right, "nextBouquet": self.p_up, "prevBouquet": self.p_down, "ok": self.ok, "cancel": self.exit}, -1)
		self["movielist"] = List()
		self["cover"] = Pixmap()
		self["handlung"] = ScrollLabel()
		self["DownloadLabel"] = ScrollLabel()
		self["progress"] = ProgressBar()
		self["progress"].hide()
		self.DL_File = None
		self.HISTORY = []
		self.onLayoutFinish.append(self.HauptMenu)

	def ZDFSetup(self):
		self.session.open(ZDFConfigScreen)

	def HauptMenu(self, index="0"):
		menu = [
			("LISTE", "ZDF Mediathek - Start", API_URL + "start-page", "", PLUGINPATH + "/img/" + "home.png", ""),
			("LISTE", "ZDF Info", API_URL + "document/zdf-info-100", "", PLUGINPATH + "/img/" + "home.png", ""),
			("LISTE", "ZDF tivi", API_URL + "document/zdftivi-fuer-kinder-100", "", PLUGINPATH + "/img/" + "home.png", ""),
			("LISTE", "Rubriken", API_URL + "categories-overview", "", PLUGINPATH + "/img/" + "endecken.png", ""),
			("LISTE", "Sendung  A - Z", API_URL + "document/sendungen-100", "", PLUGINPATH + "/img/" + "az.png", ""),
			("BROADCAST", "Sendung  Verpasst", "", "", PLUGINPATH + "/img/" + "programm.png", ""),
			("SUCHE", "Suche", "", "", PLUGINPATH + "/img/" + "suche.png", "")
			]
		self["movielist"].setList(menu)
		self["movielist"].setIndex(int(index))
		self.infos()

	def ok(self):
		current = self["movielist"].getCurrent()
		if not current:
			return
		entryType = current[0]
		if entryType == "SUCHE":
			self.session.openWithCallback(self.search, VirtualKeyBoard, title="ZDF Mediathek Suche")
		elif entryType == "PLAY":
			self.Play()
		elif entryType == "LIVE":
			self.session.open(MessageBox, "Achtung! Livestreams werden in der aktuellen Version noch nicht unterstützt.", MessageBox.TYPE_INFO)
		elif entryType == "LISTE":
			self.Cluster(current[2])
		elif entryType == "TEASER":
			self.teaser(current[2], current[7])
		elif entryType == "STAGE":
			self.Stage(current[2])
		elif entryType == "BROADCAST":
			self.Broadcast()
		else:
			self.session.open(MessageBox, entryType, MessageBox.TYPE_INFO)

	def Download(self):
		if self.DL_File:
			self.session.openWithCallback(self.DL_Stop, MessageBox, "möchten Sie den Download abbrechen?", default=True, type=MessageBox.TYPE_YESNO)
		else:
			url = self["movielist"].getCurrent()[2]
			data = ensure_str(geturl(url))
			if 'fskCheck":true' in data:
				self.session.open(MessageBox, "Das Video ist nicht für Kinder und Jugendliche geeignet und kann erst nach 22 Uhr Download werden.", MessageBox.TYPE_INFO)
				return
			liste = []
			UT = []
			filename = "".join(i for i in self["movielist"].getCurrent()[1] if i not in r'\/":*?<>|')
			if data:
				data = loads(data)
				data = data.get("document", {})
				for js in data.get("captions", []):
					if js.get("format") == "webvtt":
						UT.append(js.get("uri"))
				UT = UT[0] if UT else ""
				for js in data.get("formitaeten", []):
					url = js.get("url")
					if ".m3u8" in url:
						continue
					url = js.get("url").replace("1628k_p13v", "3360k_p36v").replace("808k_p11v", "2360k_p35v").replace("508k_p9v", "808k_p11v")
					q = filename
					if js.get("language"):
						q += " (" + str(js.get("language").upper()) + ")"
					if js.get("class", "") == "ad":
						q += "(AD)"
					if js.get("quality"):
						q += "(" + str(js.get("quality").upper()) + ")"
					liste.append((q + ".mp4", url + "##" + UT, q + ".srt"))
			if len(liste) > 1:
				self.session.openWithCallback(self.DL_Start, ChoiceBox, title="Download starten?", list=liste)

	def DL_Start(self, answer):
		if answer:
			UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:102.0) Gecko/20100101 Firefox/102.0"
			url = answer[1].split("##")
			self.DL_File = str(config.plugins.ZDF.savetopath.value) + str(answer[0])
			if path.exists(self.DL_File):
				self.session.open(MessageBox, "Datei ist schon vorhanden", MessageBox.TYPE_INFO)
				self.DL_File = None
			else:
				if config.plugins.ZDF.COVER_DL:
					downloader = downloadWithProgress(str(self["movielist"].getCurrent()[4]), str(config.plugins.ZDF.savetopath.value) + str(answer[2][:-3] + "jpg"))
					if hasattr(downloadWithProgress, "setAgent"):
						downloader.setAgent(UA)
					downloader.start()
				if config.plugins.ZDF.UT_DL.value and url[1]:
					downloader = downloadWithProgress(str(url[1]), str(config.plugins.ZDF.savetopath.value) + str(answer[2]))
					if hasattr(downloadWithProgress, "setAgent"):
						downloader.setAgent(UA)
					downloader.start()
				self["progress"].show()
				self["DownloadLabel"].show()
				self.downloader = downloadWithProgress(str(url[0]), self.DL_File)
				if hasattr(downloadWithProgress, "setAgent"):
					self.downloader.setAgent(UA)
				self.downloader.addProgress(self.DL_progress)
				self.downloader.addEnd(self.DL_finished)
				self.downloader.addError(self.DL_failed)
				self.downloader.start()

	def DL_Stop(self, answer):
		if answer:
			self.downloader.stop()
			if path.exists(self.DL_File):
				unlink(self.DL_File)
			if path.exists(self.DL_File[:-3] + "srt"):
				unlink(self.DL_File[:-3] + "srt")
			if path.exists(self.DL_File[:-3] + "jpg"):
				unlink(self.DL_File[:-3] + "jpg")
			self.DL_File = None
			self["progress"].hide()
			self["DownloadLabel"].hide()

	def DL_finished(self, s=""):
		self["progress"].hide()
		self["DownloadLabel"].hide()
		self.DL_File = None
		self.session.open(MessageBox, f"Download erfolgreich {s}", MessageBox.TYPE_INFO, timeout=5)

	def DL_failed(self, error):
		self["progress"].hide()
		self["DownloadLabel"].hide()
		self.downloader.stop()
		if path.exists(self.DL_File):
			unlink(self.DL_File)
		self.DL_File = None
		self.session.open(MessageBox, f"Download-Fehler {error}", MessageBox.TYPE_INFO)

	def DL_progress(self, recvbytes, totalbytes):
		try:
			self["DownloadLabel"].setText(str(recvbytes // 1024 // 1024) + "MB/" + str(totalbytes // 1024 // 1024) + "MB")
			self["progress"].setValue(int(100 * recvbytes // totalbytes))
		except Exception:
			pass

	def Home(self):
		self.HISTORY.clear()
		self.HauptMenu()

	def exit(self):
		if self.HISTORY:
			entries, index = self.HISTORY.pop()
			self["movielist"].setList(entries)
			self["movielist"].setIndex(index)
			self.infos()
		else:
			self.close()

	def showPage(self, entries, index):
		if not entries:
			self.session.open(MessageBox, "Kein Eintrag vorhanden", MessageBox.TYPE_INFO)
			return
		# Keep the displayed rows so Exit can restore the selection even when the API is unavailable.
		movieList = self["movielist"]
		self.HISTORY.append((movieList.getList(), movieList.getIndex()))
		movieList.setList(entries)
		movieList.setIndex(int(index))
		self.infos()

	def loadPage(self, url):
		try:
			page = loads(geturl(url))
		except (TypeError, ValueError):
			page = None
		if not isinstance(page, dict):
			self.session.open(MessageBox, "Die Seite konnte nicht geladen werden. Bitte versuchen Sie es später erneut.", MessageBox.TYPE_INFO)
			return None
		return page

	def search(self, search):
		if search:
			url = API_URL + f"search?q={quote_plus(search)}"
			self.Cluster(url)

	def Broadcast(self, index="0"):
		liste = []
		now = datetime.now()
		for i in range(0, 7):
			datum = (now + timedelta(-i)).strftime("%d-%m-%Y")
			url = API_URL + "broadcast-missed/{}".format((now + timedelta(-i)).strftime("%Y-%m-%d"))
			liste.append(("LISTE", ensure_str(datum), url, "", PLUGINPATH + "/img/" + "programm.png", "", "", index))
		self.showPage(liste, index)

	def Stage(self, url, index="0"):
		page = self.loadPage(url)
		if page is not None:
			self.showPage(self.teaserEntries(page.get("stage")), index)

	@staticmethod
	def getClusters(page):
		for key in ("cluster", "epgCluster", "broadcastCluster"):
			clusters = page.get(key)
			if isinstance(clusters, list) and clusters:
				return clusters
		return []

	def Cluster(self, url, index="0"):
		page = self.loadPage(url)
		if page is None:
			return
		entries = []
		stage = page.get("stage")
		if isinstance(stage, list) and stage and isinstance(stage[0], dict):
			entries.append(("STAGE", "Stage", url, "", ImageUrl(stage[0]), "", "", ""))
		clusters = self.getClusters(page)
		if not clusters:
			entries.extend(self.teaserEntries(page.get("results")))
		for position, cluster in enumerate(clusters):
			if not isinstance(cluster, dict):
				continue
			teasers = cluster.get("teaser")
			if not isinstance(teasers, list) or not teasers:
				continue
			if not cluster.get("name"):
				entries.extend(self.teaserEntries(teasers))
			elif isinstance(teasers[0], dict):
				entryType = "LIVE" if cluster.get("liveStream") else "TEASER"
				entries.append((entryType, cluster["name"], url, "", ImageUrl(teasers[0]), "", "", position))
		if entries and page.get("nextPageUrl"):
			entries.append(("LISTE", "Next Page", page["nextPageUrl"], "", join(PLUGINPATH, "img", "nextpage.png"), "", "", ""))
		self.showPage(entries, index)

	def teaserEntries(self, teasers):
		entries = []
		if isinstance(teasers, list):
			for teaser in teasers:
				if isinstance(teaser, dict):
					entry = self.teaserContent(teaser)
					if entry:
						entries.append(entry)
		return entries

	def teaserContent(self, js):
		if js.get("type") == "externalUrl" or js.get("currentVideoType") in ["novideo", "live"]:
			return None
		if js.get("seasonNumber"):
			title = "{} - S{}E{}{}".format(js.get("headline"), js.get("seasonNumber", "0"), js.get("episodeNumber", "0"), (" - " + js.get("titel") if "Episode" not in js.get("titel") else ""))
		else:
			title = js.get("titel")
		img = ImageUrl(js)
		plot = js.get("channel", "")
		contAttr = js.get("contentAttributes", {})
		plot += " " + contAttr.get("editorialDate", {}).get("title", "") + contAttr.get("productionYear", {}).get("title", "")
		sta = js.get("streamingOptions", {}).get("attrs", {})
		plot += " UHD" if sta.get("uhd", {}).get("enabled") is True else ""
		plot += " UT" if sta.get("ut", {}).get("enabled") is True else ""
		plot += " AD" if sta.get("ad", {}).get("enabled") is True else ""
		plot += " DGS" if sta.get("dgs", {}).get("enabled") is True else ""
		plot += " " + js.get("fsk", "").upper() if js.get("fsk", "") not in "none" else ""
		if not js.get("beschreibung", "") == js.get("textLong", "") and js.get("beschreibung") and js.get("textLong"):
			plot += "\n\n" + js.get("beschreibung") + "\n\n" + js.get("textLong")
		else:
			plot += "\n\n" + js.get("textLong") if js.get("textLong") else "\n\n" + js.get("beschreibung", "")
		plot += "\n\nGesendet am " + js.get("visibleFrom") if js.get("visibleFrom") else ""
		plot += "\nVerfügbar bis " + js.get("timetolive") + "\n" if js.get("timetolive") else ""
		plot += "in Deutschland" if js.get("geoLocation") == "de" else ""
		plot += "in Deutschland, Österreich, Schweiz" if js.get("geoLocation") == "dach" else ""
		plot += "\n\n" + js.get("brandTitle", "")
		duration = str(timedelta(seconds=int(js.get("length")))) if str(js.get("length")).isdigit() else ""
		url = js.get("url")
		Type = "PLAY" if js.get("type") == "video" else "LISTE"
		return Type, ensure_str(title), url, ensure_str(plot), img, duration, "", ""

	def teaser(self, url, teaser, index="0"):
		page = self.loadPage(url)
		if page is None:
			return
		clusters = self.getClusters(page)
		cluster = clusters[teaser] if isinstance(teaser, int) and 0 <= teaser < len(clusters) else None
		self.showPage(self.teaserEntries(cluster.get("teaser")) if isinstance(cluster, dict) else [], index)

	def Play(self):
		url = self["movielist"].getCurrent()[2]
		data = geturl(url)
		if b'fskCheck":true' in data:
			self.session.open(MessageBox, "Das Video ist nicht für Kinder und Jugendliche geeignet und kann erst nach 22 Uhr abgespielt werden.", MessageBox.TYPE_INFO)
			return
		liste = []
		try:
			payload = loads(data)
		except ValueError:
			payload = None
		document = payload.get("document") if isinstance(payload, dict) else None
		formats = document.get("formitaeten") if isinstance(document, dict) else None
		for entry in formats if isinstance(formats, list) else ():
			if not isinstance(entry, dict):
				continue
			url = entry.get("url")
			if not isinstance(url, str) or not url:
				continue
			quality = str(entry.get("quality") or "").upper()
			if ".m3u8" in url:
				quality += "(M3U8)"
			elif ".mp4" in url:
				url = url.replace("1628k_p13v", "3360k_p36v").replace("808k_p11v", "2360k_p35v").replace("508k_p9v", "808k_p11v")
				quality += "(MP4)"
			if entry.get("language"):
				quality += " " + str(entry["language"]).upper()
			if entry.get("class") == "ad":
				quality += " (AD)"
			liste.append((quality, url))
		if len(liste) > 1:
			self.session.openWithCallback(self.Play2, ChoiceBox, title="Wiedergabe starten?", list=sorted(liste, reverse=True, key=str))
		elif liste:
			self.Play2(liste[0])
		else:
			self.session.open(MessageBox, "Der Beitrag ist zurzeit nicht verfügbar. Bitte versuchen Sie es später erneut.", MessageBox.TYPE_INFO)

	def Play2(self, answer):
		answer = answer and answer[1]
		if answer:
			sref = eServiceReference(4097, 0, ensure_str(answer))
			sref.setName(self["movielist"].getCurrent()[1])
			self.session.open(MoviePlayer2, sref)

	def up(self):
		if self["movielist"]:
			self["movielist"].up()
			self.infos()

	def down(self):
		if self["movielist"]:
			self["movielist"].down()
			self.infos()

	def left(self):
		if self["movielist"]:
			self["movielist"].pageUp()
			self.infos()

	def right(self):
		if self["movielist"]:
			self["movielist"].pageDown()
			self.infos()

	def p_up(self):
		self["handlung"].pageUp()

	def p_down(self):
		self["handlung"].pageDown()

	def infos(self):
		handlung = self["movielist"].getCurrent()[3]
		self["handlung"].setText(str(handlung))
		self.show_cover()

	def show_cover(self):
		self.coverRequest = object()
		current = self["movielist"].getCurrent()
		if current is not None:
			url = current[4]
			if url.startswith("http"):
				deferToThread(geturl, url).addCallback(self.coverReady, self.coverRequest)
			elif url.startswith("/usr/"):
				self.get_cover(url)
			else:
				self.get_cover(join(PLUGINPATH, "img", "nocover.png"))

	def coverReady(self, data, request):
		# The selection may have changed or the screen may have closed during the download.
		if not data or request is not getattr(self, "coverRequest", None):
			return
		try:
			with NamedTemporaryFile(suffix=".jpg", dir="/tmp") as image:
				image.write(data)
				image.flush()
				self.get_cover(image.name)
		except OSError:
			pass

	def get_cover(self, img):
		if self["cover"].instance is None:
			return
		picload = ePicLoad()
		self["cover"].instance.setPixmap(gPixmapPtr())
		size = self["cover"].instance.size()
		picload.setPara((size.width(), size.height(), 1, 1, False, 1, "#FF000000"))
		if picload.startDecode(img, 0, 0, False) == 0:
			ptr = picload.getData()
			if ptr is not None:
				self["cover"].instance.setPixmap(ptr)
				self["cover"].show()


class MoviePlayer2(MoviePlayer):
	ENABLE_RESUME_SUPPORT = True

	def __init__(self, session, service):
		MoviePlayer.__init__(self, session, service)
		self.skinName = "MoviePlayer"

	def up(self):
		pass

	def down(self):
		pass

	def leavePlayer(self):
		if config.plugins.ZDF.SaveResumePoint.value:
			setResumePoint(self.session)
		self.close()

	def leavePlayerOnExit(self):
		self.leavePlayer()

	def doEofInternal(self, playing):
		if not playing or not self.execing:
			return
		self.close()


class ZDFConfigScreen(Setup):
	def __init__(self, session):
		Setup.__init__(self, session, "zdfmediathek", plugin="Extensions/ZDFMediathek", PluginLanguageDomain="ZDFMediathek")

	def keySelect(self):
		if self["config"].getCurrent()[1] == config.plugins.ZDF.savetopath:
			self.session.openWithCallback(self.DirectoryBrowserClosed, DirBrowser, config.plugins.ZDF.savetopath.value)
			return
		Setup.keySelect(self)

	def DirectoryBrowserClosed(self, path):
		if path:
			config.plugins.ZDF.savetopath.value = path
			self["config"].invalidateCurrent()


class DirBrowser(Screen):
	def __init__(self, session, ddir):
		Screen.__init__(self, session)
		self.skinName = ["FileBrowser"]
		self["key_red"] = StaticText("Abbrechen")
		self["key_green"] = StaticText("Speichern")
		if not path.exists(ddir):
			ddir = "/"
		self.filelist = FileList(ddir, showFiles=False)
		self["filelist"] = self.filelist
		self["FilelistActions"] = ActionMap(["SetupActions", "ColorActions"], {"cancel": self.cancel, "red": self.cancel, "ok": self.ok, "green": self.save}, -2)

	def ok(self):
		if self.filelist.canDescent():
			self.filelist.descent()

	def save(self):
		fullpath = self["filelist"].getSelection()[0]
		if fullpath is not None and fullpath.endswith("/"):
			self.close(fullpath)

	def cancel(self):
		self.close(False)
