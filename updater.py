"""Updating the app without losing anything.

Publications, notes and highlights live in the Wine prefix and are never touched: only the app's folder is replaced,
and the one it replaces is kept so that it can be put back. J is the running jwlib module.
"""
import glob, json, os, re, shutil, subprocess, threading, time

import download

DAY = 24 * 3600


def paths(J):
    return {'state': os.path.join(J.OWN, 'update.json'), 'old': J.APPDIR + '.previous', 'new': J.APPDIR + '.new',
            'notes': os.path.join(J.OWN, 'notes-backup'), 'fetch': os.path.join(J.OWN, 'download')}


def load(J):
    try:
        with open(paths(J)['state']) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(J, **changes):
    state = load(J)
    state.update(changes)
    with open(paths(J)['state'] + '.new', 'w') as f:
        json.dump(state, f)
    os.replace(paths(J)['state'] + '.new', paths(J)['state'])
    return state


def number(version):
    return tuple(int(n) for n in version.split('.'))


def version_of(folder):
    try:
        with open(os.path.join(folder, 'AppxManifest.xml'), encoding='utf-8-sig') as f:
            return re.search(r'<Identity\b[^>]*?\sVersion="([\d.]+)"', f.read()).group(1)
    except (OSError, AttributeError):
        return ''


def text(spanish_text, english_text):
    language = os.environ.get('LC_ALL') or os.environ.get('LC_MESSAGES') or os.environ.get('LANG') or ''
    return spanish_text if language.lower().startswith('es') else english_text


# --- the desktop's own windows ---------------------------------------------

def tool():
    names = ['kdialog', 'zenity']
    if 'KDE' not in os.environ.get('XDG_CURRENT_DESKTOP', '').upper():
        names.reverse()
    return next((n for n in names if shutil.which(n)), None)


def ask(question, yes, no):
    """True only if the person picks yes; with no way to ask, nothing is done"""
    if tool() == 'kdialog':
        command = ['kdialog', '--title', 'JW Library', '--yes-label', yes, '--no-label', no, '--yesno', question]
    elif tool() == 'zenity':
        command = ['zenity', '--question', '--title=JW Library', '--no-markup', '--width=460', '--ok-label=' + yes,
                   '--cancel-label=' + no, '--text=' + question]
    else:
        return False
    return subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True).returncode == 0


def tell(J, message):
    if tool() == 'kdialog':
        subprocess.run(['kdialog', '--title', 'JW Library', '--msgbox', message])
    elif tool() == 'zenity':
        subprocess.run(['zenity', '--info', '--title=JW Library', '--no-markup', '--width=460', '--text=' + message])
    else:
        J.notify(message)


def offer(question, box, yes, no):
    """a question with one ticked box: None if declined, else whether the box stayed ticked"""
    if tool() == 'kdialog':
        done = subprocess.run(['kdialog', '--title', 'JW Library', '--ok-label', yes, '--cancel-label', no,
                               '--separate-output', '--checklist', question, 'backup', box, 'on'],
                              capture_output=True, text=True)
    elif tool() == 'zenity':
        done = subprocess.run(['zenity', '--list', '--checklist', '--title=JW Library', '--width=520', '--height=300',
                               '--ok-label=' + yes, '--cancel-label=' + no, '--text=' + question, '--hide-header',
                               '--column=', '--column=', '--print-column=2', 'TRUE', box],
                              capture_output=True, text=True)
    else:
        return None
    return bool(done.stdout.strip()) if done.returncode == 0 else None


# --- notes and highlights ---------------------------------------------------

def notes_folders(J):
    data = J.PORT_FILE.split("/EBWebView")[0]
    return data + '/data/partitions', glob.glob(data + '/data/partitions/*/user-data')


def copy_notes(J, into):
    root, folders = notes_folders(J)
    shutil.rmtree(into, ignore_errors=True)
    for folder in folders:
        shutil.copytree(folder, os.path.join(into, os.path.relpath(folder, root)))
    return bool(folders)


def restore_notes(J, source):
    root, _ = notes_folders(J)
    for folder in glob.glob(source + '/*/user-data'):
        target = os.path.join(root, os.path.relpath(folder, source))
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(folder, target)


# --- update, go back, tidy up ------------------------------------------------

def newest():
    return '.'.join(map(str, download.latest()[0]))


def check_later(J):
    """once a day, quietly: what is found is offered the next time the app is opened"""
    if time.time() - load(J).get('checked', 0) < DAY:
        return

    def look():
        try:
            save(J, available=newest(), checked=time.time())
        except Exception as e:
            print('update check:', e, flush=True)

    threading.Thread(target=look, daemon=True).start()


def question(J, current, found):
    return offer(text(f'Hay una versión nueva de JW Library.\n\nTienes la {current} y está disponible la {found} '
                      '(unos 340 MB). Tus publicaciones, notas y subrayados se conservan.',
                      f'A new version of JW Library is available.\n\nYou have {current}; {found} is out (about '
                      '340 MB). Your publications, notes and highlights are kept.'),
                 text('Respaldar mis notas y subrayados por si algo falla',
                      'Back up my notes and highlights in case something goes wrong'),
                 text('Actualizar', 'Update'), text('Ahora no', 'Not now'))


def before_start(J, mode):
    """handle a menu action, or offer an update; returns (stop here, plan for an update)"""
    p, state, current = paths(J), load(J), version_of(J.APPDIR)
    if mode == '--rollback':
        go_back(J)
        return True, None
    if mode == '--remove-previous':
        if not os.path.isdir(p['old']):
            tell(J, text('No hay una versión anterior guardada.', 'There is no previous version kept.'))
        else:
            remove_previous(J)
        return True, None
    found = state.get('available', '')
    if mode == '--check-updates':
        try:
            found = newest()
        except Exception as e:
            tell(J, text(f'No se pudo buscar: {e}', f'Could not check: {e}'))
            return True, None
        save(J, available=found, checked=time.time(), skip='', declined=0)
        if not current or number(found) <= number(current):
            tell(J, text(f'Ya tienes la versión más reciente ({current}).', f'You have the newest version ({current}).'))
            return False, None
    elif not found or found == state.get('skip') or time.time() - state.get('declined', 0) < DAY:
        tidy(J)
        return False, None
    if not current or number(found) <= number(current):
        tidy(J)
        return False, None
    backup = question(J, current, found)
    if backup is None:
        save(J, declined=time.time())
        return False, None
    return False, {'from': current, 'to': found, 'backup': backup}


def apply(J, plan, say):
    """replace the app's folder; on any failure the current one stays as it is"""
    import install
    p = paths(J)
    try:
        if plan['backup']:
            say(text('Respaldando tus notas…', 'Backing up your notes…'))
            copy_notes(J, p['notes'])
        say(text('Descargando la versión nueva…', 'Downloading the new version…'))
        shutil.rmtree(p['fetch'], ignore_errors=True)
        package = download.download(p['fetch'])
        say(text('Instalando…', 'Installing…'))
        shutil.rmtree(p['new'], ignore_errors=True)
        os.makedirs(p['new'])
        install.extract(package, p['new'])
        if not os.path.isfile(os.path.join(p['new'], 'jw-library.exe')):
            raise RuntimeError('jw-library.exe is not in the package')
        shutil.rmtree(p['old'], ignore_errors=True)
        os.rename(J.APPDIR, p['old'])
        os.rename(p['new'], J.APPDIR)
        save(J, previous=plan['from'], backup=plan['backup'], updated=time.time(), proved=0, asked=False, declined=0)
    except (Exception, SystemExit) as e:
        print('update failed:', e, flush=True)
        J.notify(text(f'No se pudo actualizar; sigues con la versión {plan["from"]}.',
                      f'The update failed; you still have version {plan["from"]}.'))
    finally:
        shutil.rmtree(p['fetch'], ignore_errors=True)
        shutil.rmtree(p['new'], ignore_errors=True)


def go_back(J, ask_first=True):
    p, state, current = paths(J), load(J), version_of(J.APPDIR)
    if not os.path.isdir(p['old']):
        tell(J, text('No hay una versión anterior guardada.', 'There is no previous version kept.'))
        return False
    before = version_of(p['old'])
    if ask_first and not ask(text(f'¿Volver de la versión {current} a la {before}?',
                                  f'Go back from version {current} to {before}?'),
                             text('Volver', 'Go back'), text('Cancelar', 'Cancel')):
        return False
    if state.get('backup') and os.path.isdir(p['notes']) and ask(
            text('¿Restaurar también tus notas y subrayados a como estaban antes de actualizar?\n\nSi los restauras, '
                 'se pierde lo que anotaste después.',
                 'Also put your notes and highlights back to how they were before the update?\n\nIf you do, what you '
                 'wrote since then is lost.'),
            text('Restaurar el respaldo', 'Restore the backup'), text('Conservar las actuales', 'Keep current ones')):
        copy_notes(J, p['notes'] + '-before-going-back')        # nothing is lost for good
        restore_notes(J, p['notes'])
    shutil.rmtree(p['new'], ignore_errors=True)
    os.rename(J.APPDIR, p['new'])
    os.rename(p['old'], J.APPDIR)
    shutil.rmtree(p['new'], ignore_errors=True)
    save(J, previous='', skip=current, updated=0)              # do not offer that one again
    J.notify(text(f'Volviste a la versión {before}.', f'Back on version {before}.'))
    return True


def failed_start(J):
    """after an update that will not open: offer the previous version; True if it was put back"""
    p, state = paths(J), load(J)
    if not os.path.isdir(p['old']) or state.get('proved'):
        return False
    before = version_of(p['old'])
    if not ask(text('La versión nueva no pudo abrir.', 'The new version could not open.'),
               text(f'Volver a la {before}', f'Go back to {before}'), text('Cerrar', 'Close')):
        return False
    return go_back(J, ask_first=False)


def started(J):
    state = load(J)
    if state.get('updated') and not state.get('proved'):
        save(J, proved=time.time())
    check_later(J)


def remove_previous(J):
    p = paths(J)
    if ask(text(f'¿Borrar la versión anterior ({version_of(p["old"])})? Ya no podrás volver a ella.\n\n'
                'El respaldo de tus notas se conserva.',
                f'Delete the previous version ({version_of(p["old"])})? You will not be able to go back to it.\n\n'
                'The backup of your notes is kept.'),
           text('Borrar', 'Delete'), text('Conservar', 'Keep')):
        shutil.rmtree(p['old'], ignore_errors=True)


def tidy(J):
    """a week after a good update, ask once whether the previous version can go"""
    state = load(J)
    if state.get('proved') and not state.get('asked') and time.time() - state['proved'] > 7 * DAY \
            and os.path.isdir(paths(J)['old']):
        save(J, asked=True)
        remove_previous(J)
