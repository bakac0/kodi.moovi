"""User-initiated Kodi sign-in and local sign-out."""

from pathlib import Path
import sys

from moovi_api import MooviAPI, ProviderError, validate_origin

if __package__:
    from .account_store import AccountStore
    from .provider_origin import API_ORIGIN
else:
    from account_store import AccountStore
    from provider_origin import API_ORIGIN


def valid_input(cid, password):
    try:
        return all(value.strip() and len(value.encode("utf-8")) <= 4096 for value in (cid, password))
    except UnicodeError:
        return False


def main():
    import xbmcaddon
    import xbmcgui
    import xbmcvfs

    if sys.argv[1:] not in (["signin"], ["signout"]):
        return
    addon = xbmcaddon.Addon("service.mooviiptv")
    text = addon.getLocalizedString
    title = "Moovi IPTV Bridge"
    dialog = xbmcgui.Dialog()
    profile = xbmcvfs.translatePath(addon.getAddonInfo("profile"))
    if not Path(profile).is_absolute() or profile.startswith(("//", "\\\\")):
        dialog.ok(title, text(32013))
        return
    store = AccountStore(Path(profile) / "account")
    message = 32013
    try:
        with store.action():
            if sys.argv[1] == "signout":
                if not dialog.yesno(title, text(32014)):
                    return
                store.save(None)
                message = 32015
            else:
                validate_origin(API_ORIGIN)
                cid = dialog.input(text(32008), type=xbmcgui.INPUT_ALPHANUM)
                if not cid.strip():
                    return
                password = dialog.input(text(32009), type=xbmcgui.INPUT_ALPHANUM,
                                        option=xbmcgui.ALPHANUM_HIDE_INPUT)
                if not password.strip():
                    return
                if not valid_input(cid, password):
                    message = 32018
                else:
                    store.check_protection()
                    try:
                        session = MooviAPI.sign_in(API_ORIGIN, cid.strip(), password)
                    except ProviderError as error:
                        code = str(error)
                        message = (32016 if code == "unsupported-profile-policy" else
                                   32017 if code in ("upstream-transport-or-json", "tls-configuration") else 32012)
                    else:
                        store.save(session)
                        message = 32010
                    finally:
                        del password, cid
    except ProviderError as error:
        message = 32019 if str(error) == "account-action-busy" else 32013
    except (ImportError, OSError, ValueError):
        message = 32013
    dialog.ok(title, text(message))


if __name__ == "__main__":
    main()
