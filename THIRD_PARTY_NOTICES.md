# Third-party notices

Homework Manager uses or may bundle the following third-party components. They remain under their respective licenses; the GPL license of this project does not replace those terms. Exact versions in a release depend on the build environment. The build script copies the project notices and the installed `winotify` license into the packaged `distribution-licenses` directory.

| Component | License | License text / source |
| --- | --- | --- |
| Python | Python Software Foundation License | <https://docs.python.org/3/license.html> |
| Tcl/Tk | Tcl/Tk license terms | Included by the Python Tcl/Tk distribution; retain its `license.terms` files |
| pystray | LGPL-3.0 | <https://github.com/moses-palmer/pystray> |
| winotify | MIT | <https://github.com/versa-syahptr/winotify>; the build copies the installed package's `LICENSE` file |
| Pillow | MIT-CMU | <https://github.com/python-pillow/Pillow/blob/main/LICENSE> |
| PySide6 / Qt for Python | LGPL-3.0, GPL-2.0, GPL-3.0, or commercial; the applicable option depends on the component and distribution | <https://doc.qt.io/qtforpython-6/licenses.html> and <https://www.qt.io/development/open-source-lgpl-obligations> |
| PyInstaller | GPL-2.0-or-later with a special bootloader exception; bundled runtime hooks include Apache-2.0-licensed material | <https://github.com/pyinstaller/pyinstaller/blob/develop/COPYING.txt> |
| pypdf | BSD-3-Clause | <https://github.com/py-pdf/pypdf/blob/main/LICENSE> |
| cryptography | Apache-2.0 or BSD-3-Clause | The build copies the installed package's license files into `distribution-licenses/third_party_licenses` |

The source tree includes the project's GPL-3.0-or-later text in `LICENSE.md` and the LGPL-3.0 text in `third_party_licenses/pystray-COPYING.LGPL`; the build places both in the packaged `distribution-licenses` directory. Python, Tcl/Tk, Pillow, pystray, PyInstaller, and winotify license materials are also bundled there.

The Windows executable is produced by PyInstaller and includes Qt shared libraries through PySide6. Qt's LGPL/GPL distribution requirements depend on the exact Qt components and distribution; verify the applicable terms for each release, including any source-code and library-replacement/relinking obligations, before distributing a binary. Qt for Python's additional third-party notices are documented at <https://doc.qt.io/qtforpython-6/licenses.html>.
