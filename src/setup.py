from re import search
from setuptools import setup
import setup_translate

pkg = 'Extensions.ZDFMediathek'
with open('ZDFMediathek/__init__.py', encoding='utf-8') as f:
    version = search(r'__version__ = "([^"]+)"', f.read()).group(1)  # The version is only kept there.

setup(name='enigma2-plugin-extensions-zdfmediathek',
       version=version,
       description="Zugriff auf die ZDF-Mediathek",
       package_dir={pkg: 'ZDFMediathek'},
       packages=[pkg],
       package_data={pkg: ['*.png', '*.xml', 'maintainer.info', 'img/*.png']},
       cmdclass=setup_translate.cmdclass,  # for translation
      )
