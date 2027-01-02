#!/usr/bin/env python3
"""Download the JW Library package from Microsoft's own servers, the way the Store does for a free app.

    python3 download.py [FOLDER]

The Store catalogue says which update category the app belongs to; Windows Update's delivery service ("FE3") lists
the packages in it and gives a link to the chosen one. Nothing is signed in, and nothing about you is sent.
"""
import base64, datetime, hashlib, json, os, re, ssl, sys, urllib.error, urllib.request, uuid
import xml.etree.ElementTree as ET

PRODUCT = '9WZDNCRFJ3B4'                                   # JW Library in the Microsoft Store
PACKAGE = 'WatchtowerBibleandTractSo.45909CDBADF3C_'
CATALOGUE = f'https://displaycatalog.mp.microsoft.com/v7.0/products/{PRODUCT}?market=US&languages=en-US'
SERVICE = 'https://fe3.delivery.mp.microsoft.com/ClientWebService/client.asmx'
NS = 'http://www.microsoft.com/SoftwareDistribution/Server/ClientWebService'
WSS = 'http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-'
AGENT = 'Windows-Update-Agent/10.0.10011.16384 Client-Protocol/2.40'

# The delivery service's certificate comes from Microsoft's own authority, which Linux does not ship. This is its
# public root (https://www.microsoft.com/pki/certs/MicRooCerAut2011_2011_03_22.crt), trusted here for this only.
# SHA-256 84:7D:F6:A7:84:97:94:3F:27:FC:72:EB:93:F9:A6:37:32:0A:02:B5:61:D0:A9:1B:09:E8:7A:78:07:ED:7C:61
MICROSOFT_ROOT = """-----BEGIN CERTIFICATE-----
MIIF7TCCA9WgAwIBAgIQP4vItfyfspZDtWnWbELhRDANBgkqhkiG9w0BAQsFADCB
iDELMAkGA1UEBhMCVVMxEzARBgNVBAgTCldhc2hpbmd0b24xEDAOBgNVBAcTB1Jl
ZG1vbmQxHjAcBgNVBAoTFU1pY3Jvc29mdCBDb3Jwb3JhdGlvbjEyMDAGA1UEAxMp
TWljcm9zb2Z0IFJvb3QgQ2VydGlmaWNhdGUgQXV0aG9yaXR5IDIwMTEwHhcNMTEw
MzIyMjIwNTI4WhcNMzYwMzIyMjIxMzA0WjCBiDELMAkGA1UEBhMCVVMxEzARBgNV
BAgTCldhc2hpbmd0b24xEDAOBgNVBAcTB1JlZG1vbmQxHjAcBgNVBAoTFU1pY3Jv
c29mdCBDb3Jwb3JhdGlvbjEyMDAGA1UEAxMpTWljcm9zb2Z0IFJvb3QgQ2VydGlm
aWNhdGUgQXV0aG9yaXR5IDIwMTEwggIiMA0GCSqGSIb3DQEBAQUAA4ICDwAwggIK
AoICAQCygEGqNThNE3IyaCJNuLLx/9VSvGzH9dJKjDbu0cJcfoyKrq8TKG/Ac+M6
ztAlqFo6be+ouFmrEyNozQwph9FvgFyPRH9dkAFSWKxRxV8qh9zc2AodwQO5e7BW
6KPeZGHCnvjzfLnsDbVU/ky2ZU+I8JxImQxCCwl8MVkXeQZ4KI2JOkwDJb5xalwL
54RgpJki49KvhKSn+9GY7Qyp3pSJ4Q6g3MDOmT3qCFK7VnnkH4S6Hri0xElcTzFL
h93dBWcmmYDgcRGjuKVB4qRTufcyKYMME782XgSzS0NHL2vikR7TmE/dQgfI6B0S
/Jmpaz6SfsjWaTr8ZL22CZ3K/QwLopt3YEsDlKQwaRLWQi3BQUzK3Kr9j1uDRprZ
/LHR47PJf0h6zSTwQY9cdNCssBAgBkm3xy0hyFfj0IbzA2j70M5xwYmZSmQBbP3s
MJHPQTySx+W6hh1hhMdfgzlirrSSL0fzC/hV66AfWdC7dJse0Hbm8ukG1xDo+mTe
acY1logC8Ea4PyeZb8txiSk190gWAjWP1Xl8TQLPX+uKg09FcYj5qQ1OcunCnAfP
SRtOBA5jUYxe2ADBVSy2xuDCZU7JNDn1nLPEfuhhbhNfFcRf2X7tHc7uROzLLoax
7Dj2cO2rXBPB2Q8Nx4CyVe0096yb5MPa50c8prWPMd/FS6/r8QIDAQABo1EwTzAL
BgNVHQ8EBAMCAYYwDwYDVR0TAQH/BAUwAwEB/zAdBgNVHQ4EFgQUci06AjGQQ7kU
BU7h6qfHMdEjiTQwEAYJKwYBBAGCNxUBBAMCAQAwDQYJKoZIhvcNAQELBQADggIB
AH9yzw+3xRXbm8BJyiZb/p4T5tPw0tuXX/JLP02zrhmu7deXoKzvqTqjwkGw5biR
nhOBJAPmCf0/V0A5ISRW0RAvS0CpNoZLtFNXmvvxfomPEf4YbFGq6O0JlbXlccmh
6Yd1phV/yX43VF50k8XDZ8wNT2uoFwxtCJJ+i92Bqi1wIcM9BhS7vyRep4TXPw8h
Ir1LAAbblxzYXtTFC1yHblCk6MM4pPvLLMWSZpuFXst6bJN8gClYW1e1QGm6CHmm
ZGIVnYeWRbVmIyADixxzoNOieTPgUFmG2y/lAiXqcyqfABTINseSO+lOAOzYVgm5
M0kS0lQLAausR7aRKX1MtHWAUgHoyoL2n8ysnI8X6i8msKtyrAv+nlEex0NVZ09R
s1fWtuzuUrc66U7h14GIvE+OdbtLqPA1qibUZ2dJsnBMO5PcHd94kIZysjik0dyS
TclY6ysSXNQ7roxrsIPlAT/4CTL2kzU0Iq/dNw13CYArzUgA8YyZGUcFAenRv9FO
0OYoQzeZpApKCNmacXPSqs0xE2N2oTdvkjgefRI8ZjLny23h/FKJ3crWZgWalmG+
oijHHKOnNlA8OqTfSm7mhzvO6/DggTedEzxSjr25HTTGHdUKaj2YKXCMiSrRq4IQ
SB/c9O+lxbtVGjhjhE63bK2VVOxlIhBJF7jAHscPrFRH
-----END CERTIFICATE-----
"""

# what an ordinary Windows already has, so that the service only lists what is asked for
INSTALLED = ('1 2 3 11 19 544 549 2359974 2359977 5169044 8788830 23110993 23110994 54341900 54343656 59830006 '
             '59830007 59830008 60484010 62450018 62450019 62450020 66027979 66053150 97657898 98822896 98959022 '
             '98959023 98959024 98959025 98959026 104433538 104900364 105489019 117765322 129905029 130040031 '
             '132387090 132393049 133399034 138537048 140377312 143747671 158941041 158941042 158941043 '
             '158941044 159123858 159130928 164836897 164847386 164848327 164852241 164852246 164852252 164852253')
DEVICE = 'FlightRing=Retail;DeviceFamily=Windows.Desktop;'


def context():
    ctx = ssl.create_default_context()
    ctx.load_verify_locations(cadata=MICROSOFT_ROOT)
    return ctx


def when(seconds):
    return (datetime.datetime.now(datetime.timezone.utc)
            + datetime.timedelta(seconds=seconds)).strftime('%Y-%m-%dT%H:%M:%SZ')


def call(action, body, ticket, secured=False):
    """one SOAP request; returns the reply's text"""
    url = SERVICE + ('/secured' if secured else '')
    envelope = (
        '<s:Envelope xmlns:a="http://www.w3.org/2005/08/addressing" xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
        f'<s:Header><a:Action s:mustUnderstand="1">{NS}/{action}</a:Action>'
        f'<a:MessageID>urn:uuid:{uuid.uuid4()}</a:MessageID><a:To s:mustUnderstand="1">{url}</a:To>'
        f'<o:Security s:mustUnderstand="1" xmlns:o="{WSS}wssecurity-secext-1.0.xsd">'
        f'<Timestamp xmlns="{WSS}wssecurity-utility-1.0.xsd"><Created>{when(-60)}</Created>'
        f'<Expires>{when(300)}</Expires></Timestamp>'
        f'<wuws:WindowsUpdateTicketsToken wsu:id="ClientMSA" xmlns:wsu="{WSS}wssecurity-utility-1.0.xsd" '
        'xmlns:wuws="http://schemas.microsoft.com/msus/2014/10/WindowsUpdateAuthorization">'
        f'<TicketType Name="MSA" Version="1.0" Policy="MBI_SSL">{ticket}</TicketType>'
        '</wuws:WindowsUpdateTicketsToken></o:Security></s:Header>'
        f'<s:Body><{action} xmlns="{NS}">{body}</{action}></s:Body></s:Envelope>')
    request = urllib.request.Request(url, envelope.encode(), {
        'Content-Type': 'application/soap+xml; charset=utf-8', 'User-Agent': AGENT})
    try:
        with urllib.request.urlopen(request, timeout=120, context=context()) as reply:
            return reply.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        raise RuntimeError(f'{action}: HTTP {e.code} '
                           + ' '.join(re.findall(r'<(?:\w+:)?(?:ErrorCode|Text|Message)[^>]*>([^<]+)<',
                                                 e.read().decode('utf-8', 'replace')))[:300])


def local(element):
    return element.tag.rsplit('}', 1)[-1]


def every(root, name):
    return [e for e in root.iter() if local(e) == name]


def category():
    with urllib.request.urlopen(CATALOGUE, timeout=60) as reply:
        product = json.load(reply)['Product']
    for sku in product['DisplaySkuAvailabilities']:
        data = sku['Sku']['Properties'].get('FulfillmentData')
        if data:
            return data['WuCategoryId']
    raise RuntimeError('the Store catalogue does not say where the app is delivered from')


def newest_package(cat, ticket):
    """the newest x64-capable bundle of version 26 or later"""
    cookie = ET.fromstring(call('GetCookie', '<WindowsUpdateType>Others</WindowsUpdateType>', ticket))
    secret = every(cookie, 'EncryptedData')[0].text
    expiry = every(cookie, 'Expiration')[0].text if every(cookie, 'Expiration') else ''
    if not re.match(r'20\d\d-', expiry or ''):
        expiry = '2045-03-11T02:02:48Z'
    ids = ''.join(f'<int>{i}</int>' for i in INSTALLED.split())
    reply = call('SyncUpdates', (
        f'<cookie><Expiration>{expiry}</Expiration><EncryptedData>{secret}</EncryptedData></cookie><parameters>'
        f'<ExpressQuery>false</ExpressQuery><InstalledNonLeafUpdateIDs>{ids}</InstalledNonLeafUpdateIDs>'
        '<OtherCachedUpdateIDs></OtherCachedUpdateIDs><SkipSoftwareSync>false</SkipSoftwareSync>'
        '<NeedTwoGroupOutOfScopeUpdates>true</NeedTwoGroupOutOfScopeUpdates>'
        f'<FilterAppCategoryIds><CategoryIdentifier><Id>{cat}</Id></CategoryIdentifier></FilterAppCategoryIds>'
        '<TreatAppCategoryIdsAsInstalled>true</TreatAppCategoryIdsAsInstalled>'
        '<AlsoPerformRegularSync>false</AlsoPerformRegularSync><ComputerSpec />'
        '<ExtendedUpdateInfoParameters><XmlUpdateFragmentTypes><XmlUpdateFragmentType>Extended'
        '</XmlUpdateFragmentType></XmlUpdateFragmentTypes></ExtendedUpdateInfoParameters><ProductsParameters>'
        f'<SyncCurrentVersionOnly>false</SyncCurrentVersionOnly><DeviceAttributes>{DEVICE}</DeviceAttributes>'
        '<CallerAttributes>Interactive=1;IsSeeker=0;</CallerAttributes><Products /></ProductsParameters>'
        '</parameters>'), ticket)
    # the interesting parts come as XML escaped inside XML; &amp; is left alone so attributes stay valid
    for escaped, plain in (('&lt;', '<'), ('&gt;', '>'), ('&quot;', '"'), ('&apos;', "'")):
        reply = reply.replace(escaped, plain)
    root = ET.fromstring(reply)
    files = {f.get('InstallerSpecificIdentifier'): f for f in every(root, 'File')}
    found = []
    for update in every(root, 'UpdateInfo'):
        meta, identity = every(update, 'AppxMetadata'), every(update, 'UpdateIdentity')
        if not meta or not identity:
            continue
        name = meta[0].get('PackageMoniker') or ''
        match = re.fullmatch(re.escape(PACKAGE) + r'(\d+(?:\.\d+){3})_[A-Za-z0-9~_]+', name)
        entry = files.get(name)
        if not match or entry is None:
            continue
        kind = os.path.splitext(entry.get('FileName') or '')[1].lower()
        version = tuple(int(n) for n in match.group(1).split('.'))
        if kind == '.msixbundle' and version[0] >= 26:       # other kinds are encrypted or older apps
            found.append((version, {'name': name + kind, 'size': int(entry.get('Size') or 0),
                                    'digest': entry.get('Digest') or '', 'id': identity[0].get('UpdateID'),
                                    'revision': identity[0].get('RevisionNumber')}))
    if not found:
        raise RuntimeError('the delivery service listed no version 26 package')
    return max(found, key=lambda item: item[0])[1]


def link(package, ticket):
    reply = ET.fromstring(call('GetExtendedUpdateInfo2', (
        f'<updateIDs><UpdateIdentity><UpdateID>{package["id"]}</UpdateID>'
        f'<RevisionNumber>{package["revision"]}</RevisionNumber></UpdateIdentity></updateIDs>'
        '<infoTypes><XmlUpdateFragmentType>FileUrl</XmlUpdateFragmentType></infoTypes>'
        f'<deviceAttributes>{DEVICE}</deviceAttributes>'), ticket, secured=True))
    for location in every(reply, 'FileLocation'):
        digest, url = every(location, 'FileDigest'), every(location, 'Url')
        if url and digest and digest[0].text == package['digest']:
            return url[0].text
    raise RuntimeError('no download link was given for the package')


def fetch(url, target, package):
    """download and check against the size and digest the service announced"""
    wanted = base64.b64decode(package['digest'])
    check = hashlib.new({20: 'sha1', 32: 'sha256'}[len(wanted)])
    done, shown = 0, -10
    with urllib.request.urlopen(url, timeout=300) as reply, open(target + '.part', 'wb') as out:
        while chunk := reply.read(1 << 20):
            out.write(chunk)
            check.update(chunk)
            done += len(chunk)
            percent = done * 100 // max(package['size'], 1)
            if percent >= shown + 10:
                shown = percent
                print(f'    {percent}% of {package["size"] // 1_000_000} MB', flush=True)
    if done != package['size'] or check.digest() != wanted:
        os.remove(target + '.part')
        raise RuntimeError('the downloaded file does not match what Microsoft announced')
    os.replace(target + '.part', target)


def latest(ticket='<User/>'):
    """(version, package) of the newest one, without downloading it"""
    package = newest_package(category(), ticket)
    return tuple(int(n) for n in package['name'].split('_')[1].split('.')), package


def download(folder, ticket='<User/>'):
    """download the newest package into folder and return its path"""
    package = latest(ticket)[1]
    os.makedirs(folder, exist_ok=True)
    target = os.path.join(folder, package['name'])
    print('==> Downloading', package['name'], flush=True)
    fetch(link(package, ticket), target, package)
    return target


if __name__ == '__main__':
    try:
        print(download(sys.argv[1] if len(sys.argv) > 1 else '.'))
    except Exception as e:
        sys.exit(f'Download failed: {e}')
