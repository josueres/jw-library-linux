#!/usr/bin/env python3
"""What the AppImage runs: set everything up on the first start, then open the app."""
import fcntl, os, shutil, subprocess, sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
import jwlib


def progress():
    """a pulsing window while installing, where the desktop has a tool for it"""
    if shutil.which('zenity'):
        window = subprocess.Popen(['zenity', '--progress', '--pulsate', '--no-cancel', '--auto-close',
                                   '--title=JW Library', '--width=420', '--text=Setting up…'],
                                  stdin=subprocess.PIPE, text=True)

        def say(text):
            try:
                window.stdin.write(f'# {text}\n')
                window.stdin.flush()
            except OSError:
                pass

        return say, window.terminate
    return jwlib.notify, lambda: None


def install():
    os.makedirs(jwlib.OWN, mode=0o700, exist_ok=True)
    lock = open(os.path.join(jwlib.OWN, 'install.lock'), 'w')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        jwlib.notify('The installation is already running.')
        sys.exit(0)
    log_path = os.path.join(jwlib.OWN, 'install.log')
    say, close = progress()
    say('Setting up for the first time. This takes several minutes.')
    with open(log_path, 'w') as log:
        child = subprocess.Popen([sys.executable, '-I', os.path.join(HERE, 'install.py')], stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True)
        for line in child.stdout:
            log.write(line)
            log.flush()
            print(line, end='', flush=True)
            if line.startswith('==> '):
                say(line[4:].strip())
    close()
    if child.wait():
        jwlib.notify(f'The installation failed. Details: {log_path}')
        sys.exit(1)


def refresh_menu():
    """an AppImage replaced by a newer one brings its menu entry up to date"""
    import install
    try:
        install.menu_entry()
    except Exception as e:
        print('menu entry:', e, flush=True)


if __name__ == '__main__':
    if not os.path.isfile(os.path.join(jwlib.OWN, 'installed')):
        if jwlib.needs_browser_first():             # say so before downloading anything
            jwlib.show_browser_help(before=True)
            sys.exit(1)
        install()
    else:
        refresh_menu()
    jwlib.main()
