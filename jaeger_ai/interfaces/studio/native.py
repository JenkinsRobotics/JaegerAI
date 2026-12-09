"""Jaeger AI names on the shared Agent menu, without forking its lifecycle."""
import AppKit
import Foundation
import objc
from jaeger_agent.ui import native


class JaegerAIMenu(native.AgentMenu):
    @objc.python_method
    def build_menu(self):
        objc.super(JaegerAIMenu, self).build_menu()
        for item in self.menu.itemArray():
            item.setTitle_(str(item.title()).replace('Jaeger Agent', 'Jaeger AI'))

    @objc.python_method
    def update(self, state, appearance, device, tasks, images=None, preferences=None):
        objc.super(JaegerAIMenu, self).update(state, appearance, device, tasks, images, preferences)
        button = self.item.button()
        button.setToolTip_(str(button.toolTip() or '').replace('Jaeger Agent', 'Jaeger AI'))
        button.setAccessibilityLabel_('Jaeger AI control center')

    @objc.python_method
    def show_error(self, message):
        alert = AppKit.NSAlert.alloc().init()
        alert.setMessageText_('Jaeger AI')
        alert.setInformativeText_(message)
        alert.runModal()


def install(window, client, quit_app, rich_window, quick_window, floating_window):
    menu = JaegerAIMenu.alloc().initWithWindow_client_quit_(window, client, quit_app)
    menu.item.button().setToolTip_('Jaeger AI')
    menu.item.button().setAccessibilityLabel_('Jaeger AI control center')
    menu.rich_window, menu.quick_window = rich_window, quick_window
    from jaeger_agent.ui.native_floating import FloatingInput
    menu.floating = FloatingInput(floating_window)
    return menu


def install_product_menu():
    info = Foundation.NSBundle.mainBundle().infoDictionary()
    if info is not None:
        info['CFBundleName'] = 'Jaeger AI'
        info['CFBundleDisplayName'] = 'Jaeger AI'
    # The shared desktop imports this factory at window creation time.
    native.install = install
    try:
        from jaeger_agent.ui import titlebar
        from .native_tiling import apply_native_titlebar_tiling
        titlebar.draw_under = apply_native_titlebar_tiling
    except Exception:
        pass
