import os, re, json, time, logging, requests
from bs4 import BeautifulSoup
from datetime import datetime
import gspread
from google.oauth2.service_account import Credentials

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger(__name__)

ZENROWS_KEY = os.environ.get('ZENROWS_API_KEY', '')
GSHEET_ID   = os.environ.get('GSHEET_ID', '')
SA_JSON     = os.environ.get('GOOGLE_SERVICE_ACCOUNT', '')
# DRY_RUN=true  -> scrape as usual but NEVER touch the Google Sheet; write results to ./dry_run/ instead.
# DRY_RUN_SCOPE=amit_only -> in a dry run, only look up the Amit price-match items (skips competitors).
DRY_RUN       = os.environ.get('DRY_RUN', '').strip().lower() in ('1','true','yes')
DRY_RUN_SCOPE = os.environ.get('DRY_RUN_SCOPE', '').strip().lower()
# DRY_RUN_SCOPE=accessories -> in a dry run, only build the Accessories tab (all sites).

OUR_SITE    = 'Our Site (ksa.amt.tv)'
COMPETITORS = ['Qomra','Me Stores','Abdulwahed','Amazon SA','Noon','CameraMix','PClub','CamTime','AlamCam','CameraBox']
SOURCES     = [OUR_SITE] + COMPETITORS

URLS = {
    'lenses': {
        'our_site':   'https://ksa.amt.tv/camera-accessories/photography/lenses.html?product_brand=1',
        'qomra':      'https://qomra.pro/en/search?q=lens&filters[brand_id]=174800383&per_page=50',
        'mestores':   'https://mestores.com/en_sa/cameras-accessories/lenses?page={page}&brand%5Bfilter%5D=SONY%2C1722',
        'abdulwahed': 'https://www.abdulwahed.com/en/photography-c-868/lenses-c-879',
        'amazon':     'https://www.amazon.sa/s?k=sony+lens&i=electronics&language=en_AE&rh=p_89%3ASony',
        'noon':       'https://www.noon.com/saudi-en/electronics-and-mobiles/camera-and-photo-16165/lenses-16166/?q=sony',
        'cameramix':  'https://www.cameramix.com/Camera_Lenses',
        'pclub':      'https://pclub.com.sa/sony-1-10?limit=100',
        'camtime':    'https://camtime.sa/%D8%A7%D9%84%D8%B9%D8%AF%D8%B3%D8%A7%D8%AA-%D9%88%D9%85%D9%84%D8%AD%D9%82%D8%A7%D8%AA%D9%87%D8%A71778543834?fm=10',
        'alamcam':    'https://alamcam.sa/index.php?route=product/search&search=sony+fe+lens&limit=100',
        'camerabox':  ['https://camerabox.com.sa/en/sony/brand-1380282655',
                       'https://camerabox.com.sa/en/offers/brand-1380282655'],
    },
    'cameras': {
        'our_site':   ['https://ksa.amt.tv/camcorders-digital-cameras/photography/digital-camera.html?product_brand=1',
                       'https://ksa.amt.tv/camcorders-digital-cameras/video/digital-cinematography-cameras.html?product_brand=1'],
        'qomra':      ['https://qomra.pro/en/search?q=camera&filters[brand_id]=174800383&per_page=50',
                       'https://qomra.pro/en/search?q=fx&filters[brand_id]=174800383&per_page=50'],
        'mestores':   'https://mestores.com/en_sa/cameras-accessories/cameras?page={page}&brand%5Bfilter%5D=SONY%2C1722',
        'abdulwahed': 'https://www.abdulwahed.com/en/photography-c-868/cameras-c-869',
        'amazon':     'https://www.amazon.sa/s?k=sony+alpha+camera&i=electronics&language=en_AE&rh=p_89%3ASony',
        'noon':       'https://www.noon.com/saudi-en/electronics-and-mobiles/camera-and-photo-16165/digital-cameras-16168/?q=sony',
        'cameramix':  'https://www.cameramix.com/Sony',
        'pclub':      'https://pclub.com.sa/sony-1-10?limit=100',
        'camtime':    'https://camtime.sa/%D9%83%D8%A7%D9%85%D9%8A%D8%B1%D8%A7%D8%AA-%D8%A7%D9%84%D8%AA%D8%B5%D9%88%D9%8A%D8%B11778543751?fm=10',
        'alamcam':    'https://alamcam.sa/index.php?route=product/search&search=sony+camera&limit=100',
        'camerabox':  ['https://camerabox.com.sa/en/sony/brand-1380282655',
                       'https://camerabox.com.sa/en/offers/brand-1380282655'],
    },
}

# ── Validators ────────────────────────────────────────────────────────────────

# Accessories: a fixed list (AMIT_ACCESSORIES below), looked up with each site's
# search. Every site gets one search page per query in ACC_QUERIES.
ACC_QUERIES = ['sony cfexpress type a','sony np-fz100','sony bc-qz1','sony mrw-g3',
               'sony ecm-s1','sony ecm-w2bt','sony hvl-f46rm','sony vg-c5','sony dc-c2']
def _q(x): return requests.utils.quote(x)
URLS['accessories'] = {
    'qomra':      [f'https://qomra.pro/en/search?q={_q(x)}&filters[brand_id]=174800383&per_page=50' for x in ACC_QUERIES],
    'mestores':   [f'https://mestores.com/en_sa/?q={_q(x)}&page={{page}}' for x in ACC_QUERIES],
    'amazon':     [f'https://www.amazon.sa/s?k={_q(x)}&i=electronics&language=en_AE&rh=p_89%3ASony' for x in ACC_QUERIES],
    'noon':       ACC_QUERIES,   # parse_noon searches Noon's catalog API with this text
    'cameramix':  [f'https://www.cameramix.com/index.php?route=product/search&search={_q(x)}' for x in ACC_QUERIES],
    'pclub':      [f'https://pclub.com.sa/index.php?route=product/search&search={_q(x)}&limit=100' for x in ACC_QUERIES],
    'camtime':    [f'https://camtime.sa/index.php?route=product/search&search={_q(x)}' for x in ACC_QUERIES],
    'alamcam':    [f'https://alamcam.sa/index.php?route=product/search&search={_q(x)}&limit=100' for x in ACC_QUERIES],
    'camerabox':  [f'https://camerabox.com.sa/en/search?q={_q(x)}' for x in ACC_QUERIES],
}

NON_LENS = [
    'lens cap','lens cover','front cap','rear cap','body cap',
    'lens hood','sun shade','uv filter','cpl filter','nd filter','variable nd',
    'cleaning kit','cleaning cloth','cleaning pen',
    'tripod','monopod','ballhead','flash','speedlight',
    'battery','charger','memory card','sd card','cf card','cfexpress',
    'bag','case','pouch','strap','shoulder strap',
    'cable','usb dock','dock','software','book','manual',
    'mount adapter','lens adapter','converter',
    'cage','shooting grip','microphone','condenser',
    'screen protector','carrying case','light stand',
]
NON_CAM = [
    'tripod','bag','strap','battery','charger','memory card','sd card',
    'cf card','cfexpress','flash','filter','cleaning','lens cap','lens hood',
    'usb dock','dock','screen protector','carrying case',
    'condenser','cage','smallrig','tilta',
    'monitor','hdmi','softbox','diffuser','light stand',
    'microphone','wireless mic',
    # Specific excluded models
    'zv-1a',
    # Accessory terms that embed camera model names in SKUs (P1.R)
    'plate','nano plate','base plate','baseplate','top plate',
    'quick release','v-mount plate','battery plate','dummy battery','adapter plate',
    'vertical grip','battery grip','grip for','l-bracket','l bracket',
    'remote commander','grip extension','meike grip','cage',
]
CAM_MODELS_RE = [
    r'\ba7\s*(r|s|c|cm)?\s*(ii+|iv|v|[2-9])?\b',
    r'\ba9\s*(ii+|iii|[23])?\b',
    r'\ba1\b',
    r'\ba6[0-9]{3}[a-z]?\b',
    r'\ba5[0-9]{3}\b',
    r'\bzv-[a-z0-9]+',
    r'\bzv1[a-z]?\b',
    r'\bzve\d+\b',          # ZVE10 (no hyphen — Amazon format)
    r'\bfx[23679][a0]?\b',
    r'\bfx9\b',
    r'\bpxw-\w+',          # PXW-FX9, PXW-FS7 etc
    r'\bdsc-rx[0-9]',      # DSC-RX100, DSC-RX10 etc
    r'\brx[0-9]{3}',       # RX100 series
    r'\bilce-[\w-]+',
    r'\bilme-[\w-]+',
    r'\bdsc-[\w-]+',
    r'\brx[0-9]',
    r'\balpha\s+1\b',
    r'\balpha\s+a?\d',
    r'\balpha\s+7\s*(iv|v|iii|ii)?\b',   # Alpha 7 IV, Alpha 7 V etc
    r'\bvenice\b',          # Sony VENICE
    r'\bburano\b',          # Sony BURANO 8K
    r'\bfs[57]\b',          # FS5, FS7
]
CAM_TYPES = [
    'mirrorless camera','mirrorless digital camera','digital camera',
    'cinema camera','vlog camera','camera body',
    'interchangeable lens camera','interchangeable-lens camera',
]
LENS_ID = [' lens','g master','gm ','zeiss','vario-tessar',
           'fe pz ','e pz ',' oss','macro g','macro gm',
           'sel','dn ','dg ','dc ','hsm',
           'sony fe ','sony e ']


def extract_our_sku(url):
    """Extract Sony SKU from AMT product URL slug.
    Strategy 1: regex for SKU codes embedded in URL (e.g. ...-sel50f18f.html -> SEL50F18F)
    Strategy 2: fallback lookup table for descriptive-only URLs (e.g. sony-fe-85mm-f-1-4-gm-lens.html)
    """
    import re as _re
    m = _re.search(r'/([^/]+)\.html$', url)
    if not m: return ''
    slug = m.group(1)

    # Item numbers from Amit's list for AMT pages whose slug has no code or a misleading one
    _SLUG_SKU_OVERRIDE = {
        'sony-zv-e10-ii-digital-mirrorless-camera-16-50mm-lens-black': 'ZV-E10M2K/BQ',
        'sony-zv-e10-mirrorless-camera-16-50-mm-lens-black': 'ILCZV-E10K',
        'sony-zv-e10-mirrorless-camera-with-16-50mm-lens-black': 'ILCZV-E10K',
        'sony-a7-iv-mirrorless-camera-with-28-70mm-f-3-5-5-6-ii-lens': 'ILCE-7M4M/B',
        'sony-a6700-mirrorless-camera-with-16-50mm-ii-lens': 'ILCE-6700K',
        'sony-fe-400-800mm-f-6-3-8-g-oss-lens-sony-e': 'SEL400800G',
        'sony-zv-e1-mirrorless-camera-with-sel28-60mm-lens-black': 'ILCZV-E1K',
        'sony-fe-8-14mm-f-3-5-fisheye-g-lens-sony-e': 'SEL814G',
        'sony-cyber-shot-dsc-rx100-vii-digital-camera': 'DSC-RX100M7',
    }
    if slug in _SLUG_SKU_OVERRIDE: return _SLUG_SKU_OVERRIDE[slug]
    if _re.search(r'zv-e10-(ii|m2)\b', slug): return 'ZV-E10M2'

    # Strategy 1: regex patterns for SKU codes in URL slug
    patterns = [
        r'(ilc[ez][a-z0-9v]*-[a-z0-9]+)',   # ILCE-7M4, ILCZV-E10K
        r'(ilme-[a-z0-9]+)',                   # ILME-FX3 cinema line
        r'(selp[a-z0-9]+)',                    # SELP18105G power zoom lenses
        r'(sel[0-9][a-z0-9]+)',               # SEL50F18F, SEL2470GM2 regular lenses
        r'(zv-[a-z0-9]+)',                     # ZV-1, ZV-E10 vlog cameras
        r'(dsc-[a-z0-9]+)',                    # DSC-RX100M7 cybershot
        r'(pxw-[a-z0-9]+)',                    # PXW-FX9 broadcast
        r'(vcl-[a-z0-9]+)',                    # VCL-ECF2 converters
        r'(la-ea[0-9])',                        # LA-EA5 mount adapters
    ]
    for pat in patterns:
        m2 = _re.search(pat, slug)
        if m2:
            return m2.group(1).upper()

    # Strategy 2: lookup table for descriptive-only URLs (no SKU code in slug)
    _SLUG_SKU_MAP = {
        # FE full-frame lenses
        'sony-fe-100-400mm-f4-5-gm-oss': 'SEL100400GM',
        'sony-vario-tessar-t-fe-24-70mm-f-4-za-oss-lens': 'SEL2470Z',
        'sony-vario-tessar-t-fe-16-35mm-f-4-za-oss-lens': 'SEL1635Z',
        'sony-vario-tessar-t-e-16-70mm-f-4-za-oss-lens': 'SEL1670Z',
        'sony-sonnar-t-fe-55mm-f-1-8-za-lens': 'SEL55F18Z',
        'sony-sonnar-t-fe-35mm-f-2-8-za-lens': 'SEL35F28Z',
        'sony-sonnar-t-e-24mm-f-1-8-za-lens': 'SEL24F18Z',
        'sony-planar-t-fe-50mm-f-1-4-za-lens': 'SEL50F14Z',
        'sony-fe-pz-16-35mm-f-4-g-lens': 'SELP1635G',
        'sony-fe-90mm-f-2-8-macro-g-oss-lens': 'SEL90M28G',
        'sony-fe-85mm-f-1-8-lens': 'SEL85F18',
        'sony-fe-85mm-f-1-4-gm-lens': 'SEL85F14GM',
        'sony-fe-85mm-f-1-4-gm-ii-lens': 'SEL85F14GM2',
        'sony-fe-70-300mm-f-4-5-5-6-g-oss-lens': 'SEL70300G',
        'sony-fe-70-200mm-f-4-g-oss-lens': 'SEL70200G',
        'sony-fe-70-200mm-f-2-8-gm-oss-lens': 'SEL70200GM',
        'sony-fe-70-200mm-f-2-8-gm-oss-ii-lens': 'SEL70200GM2',
        'sony-fe-600mm-f-4-gm-oss-lens': 'SEL600F40GM',
        'sony-fe-50mm-f-2-8-macro-lens': 'SEL50M28',
        'sony-fe-50mm-f-2-5-g-lens': 'SEL50F25G',
        'sony-fe-50mm-f-1-8-lens': 'SEL50F18F',
        'sony-fe-50mm-f-1-4-gm-lens': 'SEL50F14GM',
        'sony-fe-50mm-f-1-2-gm-lens': 'SEL50F12GM',
        'sony-fe-40mm-f-2-5-g-lens': 'SEL40F25G',
        'sony-fe-35mm-f-1-8-lens-e-mount-lens-full-frame-format': 'SEL35F18F',
        'sony-fe-35mm-f-1-4-gm-lens': 'SEL35F14GM',
        'sony-fe-28mm-f-2-lens': 'SEL28F20',
        'sony-fe-28-70mm-f-2-gm-lens-sony-e': 'SEL2870GM',
        'sony-fe-24mm-f-2-8-g-lens': 'SEL24F28G',
        'sony-fe-24mm-f-1-4-gm-lens': 'SEL24F14GM',
        'sony-fe-24-70mm-f-2-8-gm-lens': 'SEL2470GM',
        'sony-fe-24-70mm-f-2-8-gm-ii-lens': 'SEL2470GM2',
        'sony-fe-24-50mm-f-2-8-g-lens-sony-e': 'SEL2450G',
        'sony-fe-24-240mm-f-3-5-6-3-oss-lens': 'SEL24240',
        'sony-fe-24-105mm-f-4-g-oss-lens': 'SEL24105G',
        'sony-fe-20mm-f-1-8-g-lens': 'SEL20F18G',
        'sony-fe-200-600mm-f-5-6-6-3-g-oss-lens': 'SEL200600G',
        'sony-fe-20-70mm-f-4-g-lens-sony-e': 'SEL2070G',
        'sony-fe-16-35mm-f-2-8-gm2-lens': 'SEL1635GM2',
        'sony-fe-16-35mm-f-2-8-gm-lens': 'SEL1635GM',
        'sony-fe-14mm-f-1-8-gm-lens': 'SEL14F18GM',
        'sony-fe-135mm-f-1-8-gm-lens': 'SEL135F18GM',
        'sony-fe-12-24mm-f-4-g-lens': 'SEL1224G',
        'sony-fe-12-24mm-f-2-8-gm-lens': 'SEL1224GM',
        'sony-fe-100mm-f-2-8-stf-gm-oss-lens': 'SEL100F28GM',
        'sony-fe-100-400mm-f-5-6-8-oss-lens': 'SEL100400G',
        'sony-fe-100-400mm-f-4-5-5-6-gm-oss-lens': 'SEL100400GM',
        'sony-fe-300mm-f-2-8-gm-oss-lens-sony-e': 'SEL300F28GM',
        # E-mount APS-C lenses
        'sony-e-pz-18-200mm-f-3-5-6-3-oss-lens': 'SELP18200',
        'sony-e-pz-18-105mm-f-4-g-oss-lens': 'SELP18105G',
        'sony-e-pz-16-50mm-f-3-5-5-6-oss-ii-lens-sony-e-black': 'SELP1650',
        'sony-e-20mm-f-2-8-lens': 'SEL20F28',
        'sony-e-18-135mm-f-3-5-5-6-oss-lens': 'SEL18135',
        'sony-e-16-55mm-f-2-8-g-lens': 'SEL1655G',
        'sony-e-15mm-f-1-4-g-lens-apsc': 'SEL15F14G',
        'sony-e-11mm-f-1-8-lens-apsc': 'SEL11F18',
        'sony-e-10-20mm-f-4-pz-g-lens-apsc': 'SELP1020G',
        'sony-e-10-18mm-f-4-oss-lens': 'SEL1018',
        # Alpha mirrorless cameras
        'sony-rx1r-iii-digital-camera': 'DSC-RX1RM3',
        'sony-alpha-a7cm2-mirrorless-digital-camera-with-28-60mm-lens-silver': 'ILCE-7CM2L/S',
        'sony-alpha-a7cm2-mirrorless-digital-camera-with-28-60mm-lens-black': 'ILCE-7CM2L/B',
        'sony-alpha-a7-iii-mirrorless-digital-camera-body-only': 'ILCE-7M3',
        'sony-alpha-a1-m2-mirrorless-digital-camera-body-only': 'ILCE-1M2',
        'sony-alpha-a6400-mirrorless-digital-camera-with-16-50mm-lens': 'ILCE-6400L',
        'sony-alpha-a7-iv-mirrorless-digital-camera-body-only': 'ILCE-7M4',
        'sony-alpha-a6400-mirrorless-digital-camera-with-18-135mm-lens': 'ILCE-6400M',
        'sony-alpha-a7s-iii-mirrorless-digital-camera-body-only': 'ILCE-7SM3',
        'sony-alpha-a7r-v-mirrorless-digital-camera-body-only': 'ILCE-7RM5',
        'sony-alpha-a7r-iv-mirrorless-digital-camera-body-only': 'ILCE-7RM4A',
        'sony-alpha-1-mirrorless-digital-camera-body-only': 'ILCE-1',
        'sony-a7-iii-mirrorless-camera-with-28-70mm-f-3-5-5-6-lens': 'ILCE-7M3K',
        'sony-alpha-a7r-vi-mirrorless-digital-camera-body-only': 'ILCE-7RM6',
        'sony-rx10v-digital-camera': 'DSC-RX10M5',
        'sony-alpha-a9-ii-mirrorless-digital-camera-body-only': 'ILCE-9M2',
        'sony-alpha-a7cr-mirrorless-digital-camera-body-only-silver': 'ILCE-7CR/S',
        'sony-alpha-a7cr-mirrorless-digital-camera-body-only-black': 'ILCE-7CR/B',
        'sony-alpha-a7cm2-mirrorless-digital-camera-body-only-silver': 'ILCE-7CM2/S',
        'sony-alpha-a7cm2-mirrorless-digital-camera-body-only-black': 'ILCE-7CM2/B',
        'sony-alpha-a7-iv-mirrorless-digital-camera-with-28-70mm-lens': 'ILCE-7M4K',
        'sony-alpha-a6600-mirrorless-digital-camera-with-18-135mm-lens': 'ILCE-6600M',
        'sony-alpha-a6600-mirrorless-digital-camera-body-only': 'ILCE-6600',
        'sony-alpha-a6400-mirrorless-digital-camera-body-only': 'ILCE-6400',
        'sony-a9-iii-mirrorless-camera': 'ILCE-9M3',
        'sony-a7-v-mirrorless-camera-with-28-70mm-ii-lens': 'ILCE-7M5K',
        'sony-a6700-mirrorless-camera-with-18-135mm-lens': 'ILCE-6700M',
        'sony-a6700-mirrorless-camera-with-16-50mm-lens': 'ILCE-6700L',
        'sony-a6700-mirrorless-camera-body-only': 'ILCE-6700',
        # Cinema line
        'sony-fx5-5k-full-frame-cinema-camera-body-only': 'ILME-FX5',
        'sony-fx5-5k-full-frame-cinema-camera-with-xlr-handle': 'ILME-FX5T',
        'sony-venice-full-frame-cinealta-35mm-6k-cine-camera': 'MPC-3610',
        'sony-venice-2-extension-system-mini-cbk-3621xs': 'CBK-3621XS',
        'sony-venice-2-digital-motion-picture-camera-8k': 'MPC-3628',
        'sony-fx6-full-frame-cinema-camera-body-only': 'ILME-FX6',
        'sony-fx2-digital-cinema-camera-with-xlr-handle-unit': 'ILME-FX2T',
        'sony-fx2-digital-cinema-camera-body': 'ILME-FX2',
        'sony-burano-8k-digital-motion-picture-camera': 'MPC-3626',
    }
    return _SLUG_SKU_MAP.get(slug, '')



def norm(s):
    # Normalize Greek alpha and unicode dashes/quotes (P0.0)
    s = s.replace('α','a').replace('Α','A')
    s = re.sub(r'[\u2010-\u2015\u2212\u2013\u2014]', '-', s)  # en/em-dash → hyphen
    s = s.replace('\u2019',"'").replace('\u2018',"'")
    return s.lower().strip()

def tr_east(s):
    for i,c in enumerate('٠١٢٣٤٥٦٧٨٩'): s=s.replace(c,str(i))
    return s.replace('٬',',')

def is_lens(name):
    n=norm(name)
    if any(k in n for k in NON_LENS): return False
    if re.search(r'\b(mirrorless camera|mirrorless digital camera|digital camera|vlog camera|cinema camera|camera body)\b',n): return False
    # Reject if name is primarily a camera (has camera model + camera-type word)
    has_cam_model=any(re.search(p,n) for p in CAM_MODELS_RE)
    has_cam_word=bool(re.search(r'\b(mirrorless|cinema|vlog|digital|camera|camcorder)\b',n))
    if has_cam_model and has_cam_word: return False
    if not re.search(r'\d+\s*mm',n): return False
    has_aperture=bool(re.search(r'\bf/?[\s]?\d+\.?\d*',n))
    has_id=any(k in n for k in LENS_ID)
    return has_aperture or has_id

def is_camera(name):
    n=norm(name)
    has_model=any(re.search(p,n) for p in CAM_MODELS_RE)
    # P1.G: only block NON_CAM when no camera model present
    if not has_model and any(k in n for k in NON_CAM): return False
    # Block hard accessory terms even with a model (P1.R)
    if any(k in n for k in ['vertical grip','battery grip','baseplate','base plate',
                             'cage','top plate','nano plate','l-bracket','dummy battery',
                             'adapter plate','quick release']): return False
    # P1.H: every model mention is AFTER 'for/fits/compatible' → accessory listing cameras
    compat=re.search(r'\b(for|fits|compatible with|suitable for)\b',n)
    if compat and not any(re.search(p,n[:compat.start()]) for p in CAM_MODELS_RE): return False
    is_pure_lens=(bool(re.search(r'\d+\s*mm',n)) and
                  bool(re.search(r'\bf/?[\s]?\d+\.?\d*',n)) and
                  any(k in n for k in [' lens','g master','vario-tessar','fe pz','e pz']) and
                  not re.search(r'\b(mirrorless|digital camera|cinema camera|vlog camera)\b',n))
    if is_pure_lens: return False
    has_model=any(re.search(p,n) for p in CAM_MODELS_RE)
    has_type=any(k in n for k in CAM_TYPES)
    return has_model or has_type

def slug_to_name(slug):
    """Convert URL slug to clean Sony product name."""
    s = slug.rstrip('/- ').split('?')[0]
    s = re.sub(r'\.html?$', '', s, flags=re.I)
    # Remove trailing numeric IDs: -p-5006409, -2-1693, -3496 etc.
    s = re.sub(r'[-_]p[-_]\d+$', '', s)
    s = re.sub(r'[-_]\d{4,}$', '', s)
    s = re.sub(r'[-_]\d+-\d+$', '', s)
    # Restore ZV model hyphens BEFORE general substitution
    s = re.sub(r'\b(zv)[-_](e?\d+[a-z0-9]*)', r'\1-\2', s, flags=re.I)
    s = re.sub(r'\b(ilce|ilme|dsc|sel)[-_](\w+)', r'\1-\2', s, flags=re.I)
    # Aperture: f-3-5-5-6 → f3.5-5.6, f-1-8 → f1.8
    s = re.sub(r'\bf[-_](\d)[-_](\d)[-_](\d)[-_](\d)\b', r'f\1.\2-\3.\4', s, flags=re.I)
    s = re.sub(r'\bf[-_](\d)[-_](\d)\b', r'f\1.\2', s, flags=re.I)
    s = re.sub(r'\bf[-_](\d{1,2})\b', r'f\1', s, flags=re.I)
    # Focal ranges: 16-50mm
    s = re.sub(r'(\d{2,3})[-_](\d{2,3})[-_]?(mm)', r'\1-\2mm', s, flags=re.I)
    # Remove ILCE/ILME/P SKU junk at end
    s = re.sub(r'[-_]?(ilce|ilme)[-_]?\w*\s*$', '', s, flags=re.I)
    s = re.sub(r'[-_][a-z]-\d+\s*$', '', s, flags=re.I)
    # Replace remaining separators
    s = re.sub(r'[-_]', ' ', s)
    s = re.sub(r'\s+', ' ', s).strip()
    # Ensure Sony prefix
    if not re.match(r'sony\b', s, re.I):
        s = 'Sony ' + s
    # Smart title case
    words = s.split()
    result = []
    FORCE_UPPER = {'ii','iii','iv','xlr','usb','sel','fe','oss','gm','aps','dsc'}
    FORCE_LOWER = {'with','and','or','for','the','a','an','of','in','to','by'}
    # Preserve case for known prefixes
    FORCE_EXACT = {'sony':'Sony','zv':'ZV','fx':'FX','ilce':'ILCE','ilme':'ILME'}
    for i, w in enumerate(words):
        wl = w.lower()
        if wl in FORCE_EXACT: result.append(FORCE_EXACT[wl])
        elif wl in FORCE_UPPER: result.append(w.upper())
        elif wl in FORCE_LOWER and i > 0: result.append(wl)
        else: result.append(w.capitalize())
    return ' '.join(result)

def fix_arabic(name, url, val):
    """If name is Arabic or a raw slug code, replace with slug-derived name."""
    if any('\u0600'<=c<='\u06FF' for c in name):
        # Try path segments from the end, skip pure Arabic/number segments
        parts = [p for p in url.split('/') if p and not p.startswith('?')]
        for part in reversed(parts):
            part = part.split('?')[0]
            # Must contain Latin characters (actual slug)
            if not re.search(r'[a-zA-Z]{3,}', part): continue
            sn = slug_to_name(part)
            if sn and len(sn) > 10 and val(sn):
                return sn
    return name

def pparse(text):
    t=tr_east(str(text))
    nums=re.findall(r'[\d]+(?:[,،][\d]+)*(?:\.[\d]+)?',t)
    for n in nums:
        clean=n.replace(',','').replace('،','').split('.')[0]
        try:
            v=float(clean)
            if 100 < v < 200000: return v  # cap at 200k SAR — higher values are parsing artifacts
        except: continue
    return None

def detect_avail(item):
    """Robustly detect product availability from any HTML element."""
    t=item.get_text().lower()
    # Strong OUT OF STOCK signals (check these first)
    OOS=['out of stock','sold out','غير متوفر','نفد المخزون','نفذ','نفد',
         'notify me when in stock','notify me when available','notify when available',
         'notify when in stock','تنبيهي عند توفره','unavailable','not available',
         'enquire now','pre-order']
    if any(x in t for x in OOS): return 'Out of Stock'
    # Strong IN STOCK signals
    INS=['add to cart','add to bag','buy now','أضف للسلة','أضف إلى السلة',
         'in stock','متوفر','buy now']
    if any(x in t for x in INS): return 'In Stock'
    return 'In Stock'  # default

# ── HTTP helpers ──────────────────────────────────────────────────────────────
_FETCH_BUDGET=[None]   # when set to a number, fetches beyond it return None (accessory searches)
def _budget_ok():
    if _FETCH_BUDGET[0] is None: return True
    if _FETCH_BUDGET[0]<=0: return False
    _FETCH_BUDGET[0]-=1; return True

def zenrows_js(url, wait=10000, scroll=False, retries=2, timeout=90):
    if not _budget_ok(): return None
    p={'apikey':ZENROWS_KEY,'url':url,'antibot':'true','premium_proxy':'true',
       'js_render':'true','proxy_country':'sa','wait':str(wait)}
    if scroll:
        p['js_instructions']=json.dumps([
            {'scroll_y':5000},{'wait':2000},
            {'scroll_y':10000},{'wait':2000},
            {'scroll_y':16000},{'wait':2000},
            {'scroll_y':22000},{'wait':2000},
            {'scroll_y':28000},{'wait':2000},
            {'scroll_y':35000},{'wait':2000},
            {'scroll_y':42000},{'wait':2500},
            {'scroll_y':50000},{'wait':3000}])
    for a in range(retries+1):
        try:
            r=requests.get('https://api.zenrows.com/v1/',params=p,timeout=timeout)
            r.raise_for_status(); return r.text
        except Exception as e:
            log.warning(f'ZenRows JS attempt {a+1}: {e}')
            if a<retries: time.sleep(5)
    return None

def zenrows_std(url, retries=2):
    if not _budget_ok(): return None
    p={'apikey':ZENROWS_KEY,'url':url,'antibot':'true','premium_proxy':'true','proxy_country':'sa'}
    for a in range(retries+1):
        try:
            r=requests.get('https://api.zenrows.com/v1/',params=p,timeout=60)
            r.raise_for_status(); return r.text
        except Exception as e:
            log.warning(f'ZenRows std attempt {a+1}: {e}')
            if a<retries: time.sleep(5)
    return None

def plain(url, ssl=True, retries=2):
    if not _budget_ok(): return None
    h={'User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
       'Accept-Language':'en-US,en;q=0.9'}
    for a in range(retries+1):
        try:
            r=requests.get(url,headers=h,timeout=30,verify=ssl)
            r.raise_for_status(); return r.text
        except Exception as e:
            log.warning(f'plain_get attempt {a+1}: {e}')
            if a<retries: time.sleep(3)
    return None

# ── Shared parsers ────────────────────────────────────────────────────────────
def opencart_parse(html, base_url, label, validator):
    soup=BeautifulSoup(html,'lxml')
    items=soup.select('.product-thumb,.product-layout,[class*="product-item"]')
    log.info(f'[{label}] found {len(items)} items')
    if not items:
        body=soup.find('body')
        log.warning(f'[{label}] snippet: {str(body)[:300] if body else html[:300]}')
    results=[]; seen=set(); logged=0
    for item in items:
        try:
            ne=(item.select_one('.caption h4 a') or item.select_one('.product-name a') or
                item.select_one('h4 a') or item.select_one('h3 a') or item.select_one('h2 a') or
                item.select_one('[class*="product-title"] a') or item.select_one('[class*="name"] a') or
                item.select_one('a[href]'))
            if not ne: continue
            name=ne.get_text(strip=True); link=ne.get('href','').strip()
            if not name or len(name)<3: continue
            if not link.startswith('http'): link=base_url+link
            if link in seen: continue
            seen.add(link)
            if logged<3: log.info(f'[{label}] candidate: {name[:80]}'); logged+=1
            name=fix_arabic(name,link,validator)
            if not validator(name): continue
            pe=item.select_one('.price-new,.price-normal,.price,[class*="price"]')
            price=pparse(tr_east(pe.get_text(strip=True))) if pe else None
            avail=detect_avail(item)
            results.append({'name':name,'price':price,'availability':avail,'url':link})
        except Exception as e: log.debug(f'[{label}] {e}')
    return results

_INSTALMENT_RE=re.compile(r'tabby|tamara|mispay|madfu|emkan|baseeta|instal+ment|split in|payments? of|/\s*month|per month|قسط|أقساط|اقساط|تقسيط|دفعات|شهري|شهريا')
def _is_instalment(el):
    """True when a price element is a buy-now-pay-later widget (e.g. Tabby/Tamara "4 payments of ...").
    Those show a quarter of the real price, so they must never be read as the product price."""
    node=el
    for _ in range(4):
        if node is None or not hasattr(node,'get'): break
        cls=' '.join(node.get('class') or [])+' '+(node.get('id') or '')+' '+(node.name or '')
        if _INSTALMENT_RE.search(cls.lower()): return True
        node=node.parent
    return bool(_INSTALMENT_RE.search(el.get_text(' ',strip=True).lower()))

def salla_parse(html, base_url, label, validator):
    soup=BeautifulSoup(html,'lxml')
    items=soup.select('custom-salla-product-card,s-product-card-entry,[class~="s-product-card-entry"],[data-product-id]')
    log.info(f'[{label}] found {len(items)} salla items')
    if not items:
        body=soup.find('body')
        log.warning(f'[{label}] snippet: {str(body)[:300] if body else html[:300]}')
    results=[]; seen=set(); logged=0
    for item in items:
        try:
            te=item.select_one('h1.s-product-card-content-title a,h2.s-product-card-content-title a,.s-product-card-content-title a')
            if not te: te=item.select_one('a[aria-label][href]')
            if not te: te=item.select_one('a[href]')
            if not te: continue
            name=te.get('aria-label','').strip() or te.get_text(strip=True)
            link=te.get('href','').strip()
            if not link.startswith('http'): link=base_url+link
            if link in seen: continue
            seen.add(link)
            if not name or re.match(r'^P\d+$',name):
                img=item.select_one('img[alt]')
                if img: name=img.get('alt','').strip()
            if not name:
                slug=link.rstrip('/').split('/')[-1].split('?')[0]
                name=slug_to_name(slug)
            name=fix_arabic(name,link,validator)
            if logged<3: log.info(f'[{label}] candidate: {name[:80]}'); logged+=1
            if not validator(name): continue
            pe=item.select_one('.s-product-card-sale-price h4,.s-product-card-sale-price span,.s-product-card-price')
            price=pparse(tr_east(pe.get_text(strip=True))) if pe and not _is_instalment(pe) else None
            if not price:
                for el in item.select('h4,[class*="price"]'):
                    if _is_instalment(el): continue
                    p=pparse(tr_east(el.get_text(strip=True)))
                    if p and p>100: price=p; break
            avail=detect_avail(item)
            results.append({'name':name,'price':price,'availability':avail,'url':link})
        except Exception as e: log.debug(f'[{label}] {e}')
    log.info(f'[{label}] returning {len(results)} valid items')
    return results

# ── Site parsers ──────────────────────────────────────────────────────────────
def parse_our_site(pt):
    base=URLS[pt]['our_site']; val=validator_for(pt)
    urls_to_scrape=base if isinstance(base,list) else [base]
    products=[]; seen=set()
    for base_url in urls_to_scrape:
        page=1
        while page<=20:
            url=f"{base_url}&p={page}" if page>1 else base_url
            log.info(f'[Our Site] page {page} ({base_url.split("/")[-1][:30]})')
            html=zenrows_js(url,wait=8000)
            if not html:
                log.warning(f'[Our Site] no HTML p{page}, retrying with wait=15000')
                html=zenrows_js(url,wait=15000)
            if not html: break
            soup=BeautifulSoup(html,'lxml')
            items=soup.select('li.product-item,.product-item-info')
            if not items:
                items=soup.select('[class*="product-item"]')
            # If page returns 0 items, retry once with longer wait
            if not items:
                log.warning(f'[Our Site] 0 items on p{page}, retrying with wait=20000')
                html=zenrows_js(url,wait=20000)
                if html:
                    soup=BeautifulSoup(html,'lxml')
                    items=soup.select('li.product-item,.product-item-info')
                    if not items: items=soup.select('[class*="product-item"]')
            log.info(f'[Our Site] found {len(items)} items p{page}')
            if not items: break
            nf=0; rejected=0
            for item in items:
                try:
                    ne=item.select_one('.product-item-name a,.product-item-link')
                    le=item.select_one('a.product-item-link,.product-item-name a')
                    if not ne: continue
                    name=ne.get_text(strip=True)
                    link=le['href'] if le and le.get('href') else ''
                    if link in seen: continue
                    seen.add(link); name=fix_arabic(name,link,val)
                    if not val(name):
                        rejected+=1
                        if rejected<=3: log.info(f'[Our Site] REJECTED: {name[:60]}')
                        continue
                    # Skip DISCONTINUED products
                    item_html_lower=str(item).lower()
                    if 'discontinued' in item_html_lower:
                        log.info(f'[Our Site] SKIP DISCONTINUED: {name[:60]}')
                        continue
                    price=None
                    for sel in ['[data-price-type="finalPrice"] .price','.special-price .price','.price-box .price','.price']:
                        pe=item.select_one(sel)
                        if pe:
                            price=pparse(pe.get_text(strip=True))
                            if price: break
                    if len(products)==0:
                        pe_raw=item.select_one('.price')
                        log.info(f'[Our Site] first price raw: {pe_raw.get_text(strip=True) if pe_raw else "NOT FOUND"}')
                    # Availability
                    if ('out-of-stock' in item_html_lower or 'out of stock' in item_html_lower or
                        'notify' in item_html_lower or 'sold-out' in item_html_lower or
                        'product-item-info-unavailable' in item_html_lower or
                        'enquire now' in item_html_lower or 'enquire-now' in item_html_lower or
                        'استفسر' in str(item)):
                        avail='Out of Stock'
                    elif item.select_one('[class*="tocart"],[class*="to-cart"],[title*="Cart"]'):
                        avail='In Stock'
                    elif not price:
                        avail='Out of Stock'
                    else:
                        avail='In Stock'
                    sku=extract_our_sku(link)
                    if not sku: log.warning(f'[Our Site] NO_SKU: {name[:60]} | url={link}')
                    products.append({'name':name,'price':price,'availability':avail,'url':link,'sku':sku}); nf+=1
                except Exception as e: log.debug(f'[Our Site] {e}')
            log.info(f'[Our Site] p{page}: {nf} valid, {rejected} rejected')
            if nf==0 and len(items)==0: break  # Only break if no items at all
            if nf==0 and page>1: break  # Break if we got items but none valid on subsequent pages
            page+=1
    log.info(f'[Our Site] {pt}: {len(products)}'); return products


# ── Amit price-match items missing from the category pages ───────────────────
# Products on Amit's Sony price-match list (Dec 2026) that the category pages
# above don't return. Each one is looked up on the AMT site search and added
# to Our Site's products, so it gets a row in the Cameras / Lenses tab like
# any other product. Everything else in the tabs stays as it is.
#   sku:   the item number on Amit's list (used as the row's SKU)
#   pt:    which tab it belongs to
#   q:     search terms tried on ksa.amt.tv, in order
#   must:  every group must match the product name+url (any word in a group)
AMT_SEARCH_URL = 'https://ksa.amt.tv/catalogsearch/result/?q={q}'
AMIT_EXTRAS = [
    {'sku':'SELP28135G','pt':'lenses',
     'q':['SELP28135G','FE PZ 28-135mm'],
     'must':[['28-135','28135'],['pz','selp']]},
    {'sku':'SELC1635G','pt':'lenses',
     'q':['SELC1635G','FE C 16-35mm T3.1'],
     'must':[['16-35','1635'],['t3.1','t3-1','selc','fe c ','fe-c-']]},
    {'sku':'ILCE-7M3SI2470','pt':'cameras',
     'q':['ILCE-7M3SI2470','a7 III Sigma 24-70','ILCE-7M3 Sigma'],
     'must':[['sigma'],['24-70','2470'],['a7 iii','a7iii','a7 3','7m3','alpha 7 iii']]},
    {'sku':'ILCE-7M4/B-Sigma 2470','pt':'cameras',
     'q':['ILCE-7M4 Sigma','a7 IV Sigma 24-70'],
     'must':[['sigma'],['24-70','2470'],['a7 iv','a7iv','a7 4','7m4','alpha 7 iv']]},
]

def _amit_text(name,url):
    return (norm(name)+' '+(url or '').lower().replace('_','-'))

def _amit_hit(target,name,url):
    t=_amit_text(name,url)
    return all(any(w in t for w in grp) for grp in target['must'])

def tidy_name(n):
    """'SonyNP-FZ100Rechargeable Battery' -> 'Sony NP-FZ100 Rechargeable Battery' (AMT glues brand, code and title)."""
    if not n: return n
    n=re.sub(r'^Sony(?=[A-Z0-9])','Sony ',n)
    n=re.sub(r'\b([A-Z0-9-]*\d[A-Z0-9-]*)(?=[A-Z][a-z]{2,})',r'\1 ',n)   # model code (has a digit) glued to the next word
    return re.sub(r'\s+',' ',n).strip()

def _amt_items(html):
    """Parse product tiles from an AMT (Magento) listing or search page."""
    out=[]
    soup=BeautifulSoup(html,'lxml')
    items=soup.select('li.product-item,.product-item-info') or soup.select('[class*="product-item"]')
    seen=set()
    for item in items:
        ne=item.select_one('.product-item-name a,.product-item-link')
        if not ne: continue
        name=tidy_name(ne.get_text(' ',strip=True)); link=ne.get('href') or ''
        if not name or link in seen: continue
        seen.add(link)
        low=str(item).lower()
        price=None
        for sel in ['[data-price-type="finalPrice"] .price','.special-price .price','.price-box .price','.price']:
            pe=item.select_one(sel)
            if pe:
                price=pparse(pe.get_text(strip=True))
                if price: break
        if ('out-of-stock' in low or 'out of stock' in low or 'notify' in low or 'sold-out' in low or
            'product-item-info-unavailable' in low or 'enquire now' in low or 'enquire-now' in low or
            'استفسر' in str(item) or not price):
            avail='Out of Stock'
        else:
            avail='In Stock'
        out.append({'name':name,'price':price,'availability':avail,'url':link,
                    'discontinued':'discontinued' in low})
    return out

def _amt_product_page(html,url):
    """Name, price (incl. VAT, as on the listing tiles) and stock from an AMT product page."""
    soup=BeautifulSoup(html,'lxml')
    def meta(*keys):
        for k in keys:
            m=soup.find('meta',attrs={'property':k}) or soup.find('meta',attrs={'name':k}) or soup.find('meta',attrs={'itemprop':k})
            if m and m.get('content'): return m['content'].strip()
        return None
    h1=soup.select_one('h1.page-title, h1 .base, h1')
    name=tidy_name((h1.get_text(' ',strip=True) if h1 else None) or meta('og:title'))
    price=pparse(meta('product:price:amount','price') or '')
    if not price:
        pe=soup.select_one('.product-info-main [data-price-type="finalPrice"] .price, .product-info-main .price')
        price=pparse(pe.get_text(strip=True)) if pe else None
    av=(meta('product:availability','availability') or '').lower()
    st=soup.select_one('.product-info-main .stock')
    stc=' '.join(st.get('class',[])) if st else ''
    if 'out' in av or 'unavailable' in stc or not price: avail='Out of Stock'
    elif 'in stock' in av or 'instock' in av or 'available' in stc: avail='In Stock'
    else: avail='In Stock' if price else 'Out of Stock'
    if not name: return None
    return {'name':name,'price':price,'availability':avail,'url':url,
            'discontinued':'discontinued' in html.lower()[:200000] and 'discontinued' in name.lower()}

def find_amit_extras(pt,our):
    """Look up Amit-list items that the category scrape didn't return.
    Returns (added_products, report_rows)."""
    added=[]; report=[]
    have_skus={(o.get('sku') or '').upper() for o in our}
    for t in [x for x in AMIT_EXTRAS if x['pt']==pt]:
        already=[o for o in our if (o.get('sku') or '').upper()==t['sku'].upper()
                 or _amit_hit(t,o['name'],o['url'])]
        if already:
            report.append({'sku':t['sku'],'tab':pt,'status':'already in category scrape',
                           'name':already[0]['name'],'url':already[0]['url'],'searched':''})
            continue
        found=None; tried=[]
        for q in t['q']:
            url=AMT_SEARCH_URL.format(q=requests.utils.quote(q))
            tried.append(url)
            log.info(f'[Amit extras] {t["sku"]}: searching {url}')
            html=zenrows_js(url,wait=8000) or zenrows_js(url,wait=15000)
            if not html: continue
            hits=[p for p in _amt_items(html) if _amit_hit(t,p['name'],p['url'])]
            log.info(f'[Amit extras] {t["sku"]}: {len(hits)} matching tile(s) for "{q}"')
            live=[p for p in hits if not p['discontinued']]
            if live or hits:
                found=(live or hits)[0]; break
        if not found:
            report.append({'sku':t['sku'],'tab':pt,'status':'not found on AMT site',
                           'name':'','url':'','searched':' | '.join(tried)})
            continue
        if found['discontinued']:
            report.append({'sku':t['sku'],'tab':pt,'status':'found but marked discontinued (not added)',
                           'name':found['name'],'url':found['url'],'searched':' | '.join(tried)})
            continue
        sku=t['sku']   # always Amit's item number, so bundles don't collide with the plain body
        if sku.upper() in have_skus:
            report.append({'sku':t['sku'],'tab':pt,'status':f'found, same SKU {sku} already in tab',
                           'name':found['name'],'url':found['url'],'searched':' | '.join(tried)})
            continue
        prod={'name':found['name'],'price':found['price'],'availability':found['availability'],
              'url':found['url'],'sku':sku}
        added.append(prod); have_skus.add(sku.upper())
        report.append({'sku':t['sku'],'tab':pt,'status':'found and added',
                       'name':found['name'],'url':found['url'],'price':found['price'],
                       'availability':found['availability'],'searched':' | '.join(tried)})
        log.info(f'[Amit extras] ADDED {t["sku"]}: {found["name"][:60]} | {found["price"]} | {found["availability"]}')
    return added,report


# ── Accessories (Amit price-match list) ───────────────────────────────────────
# Each accessory is recognised by its model code (e.g. NP-FZ100). CFexpress
# cards are also recognised by "CFexpress Type A" + capacity, since many
# shops don't print the CEA-G code.
AMIT_ACCESSORIES = [
    # amt_urls: the AMT product page, used when the site search doesn't return a tile we can
    # tie to the SKU (the name has no model code, or the KSA name is in Arabic).
    {'sku':'BC-QZ1',   'codes':['bcqz1'],
     'amt_urls':['https://ksa.amt.tv/sony-battery-charger-for-np-fz100.html']},
    {'sku':'NP-FZ100', 'codes':['npfz100']},
    {'sku':'MRW-G3',   'codes':['mrwg3'],
     'amt_urls':['https://ksa.amt.tv/sony-cfexpress-4-0-type-a-card-reader.html']},
    {'sku':'ECM-S1',   'codes':['ecms1']},
    {'sku':'ECM-W2BT', 'codes':['ecmw2bt']},
    {'sku':'DC-C2',    'codes':['dcc2'],
     'amt_urls':['https://ksa.amt.tv/sony-dc-c2-dc-coupler.html']},
    {'sku':'HVL-F46RM','codes':['hvlf46rm']},
    {'sku':'VG-C5',    'codes':['vgc5']},
    {'sku':'CEA-G80T', 'codes':['ceag80t'], 'cfx_gb':80},
    {'sku':'CEA-G160T','codes':['ceag160t'],'cfx_gb':160},
    {'sku':'CEA-G240T','codes':['ceag240t'],'cfx_gb':240,
     'amt_urls':['https://ksa.amt.tv/sony-240gb-cfexpress-4-0-type-a-tough-memory-card.html']},
    {'sku':'CEA-G320T','codes':['ceag320t'],'cfx_gb':320},
    {'sku':'CEA-G480T','codes':['ceag480t'],'cfx_gb':480,
     'amt_urls':['https://ksa.amt.tv/sony-480gb-cfexpress-4-0-type-a-tough-memory-card.html']},
    {'sku':'CEA-G960T','codes':['ceag960t'],'cfx_gb':960},
]
_ACC_OTHER_BRAND = re.compile(r'\b(smallrig|neewer|patona|jupio|kingma|newell|baxxtar|ulanzi|godox|pgytech|ruggard|wasabi|vemico|dummy|replacement)\b')
_ACC_COMPAT = re.compile(r'\b(compatible|for|fits|suitable)\b')

def acc_key(name, url=''):
    """Return the Amit accessory SKU this product is, or None.
    Only a code that comes before "for/compatible/fits" counts, so
    "Charger for Sony NP-FZ100" is not the battery itself."""
    n=norm(name or '')
    if _ACC_OTHER_BRAND.search(n): return None
    m=_ACC_COMPAT.search(n)
    head=n[:m.start()] if m else n
    hc=re.sub(r'[^a-z0-9]','',head)
    for a in AMIT_ACCESSORIES:
        if any(c in hc for c in a['codes']): return a['sku']
    if 'cfexpress' in hc and ('typea' in hc or 'cea' in hc) and 'sony' in n:
        mm=re.search(r'(?<!\d)(\d{2,4})\s?gb\b',head)
        if mm:
            gb=int(mm.group(1))
            for a in AMIT_ACCESSORIES:
                if a.get('cfx_gb')==gb: return a['sku']
    # Fall back to the product URL (AMT slugs often carry the model code)
    if ('sony' in n or 'سوني' in (name or '')) and url:
        uc=re.sub(r'[^a-z0-9]','',url.lower().split('?')[0].rsplit('/',1)[-1])
        for a in AMIT_ACCESSORIES:
            if any(c in uc for c in a['codes']): return a['sku']
    return None

def is_accessory(name): return acc_key(name) is not None
def acc_score(a,b):
    ka=acc_key(a); return 100 if ka and ka==acc_key(b) else 0

def validator_for(pt):
    return {'lenses':is_lens,'cameras':is_camera,'accessories':is_accessory}[pt]
def scorer_for(pt):
    return {'lenses':lens_score,'cameras':cam_score,'accessories':acc_score}[pt]

def _acc_english_name(name,url,sku):
    """English name for an accessory AMT shows in Arabic, from its page link, with the model code written properly."""
    nm=fix_arabic(name,url,is_accessory)
    if nm==name: return name
    code_sp=re.escape(sku.replace('-',' ')).replace(r'\ ',r'[\s-]?')
    nm,n=re.subn(code_sp,sku,nm,flags=re.I)
    nm=re.sub(r'(?i)\bcfexpress\b','CFexpress',nm); nm=re.sub(r'(?i)\b(\d+)gb\b',r'\1GB',nm)
    nm=re.sub(r'\b4 0\b','4.0',nm); nm=re.sub(r'\bType a\b','Type A',nm); nm=re.sub(r'\bTough\b','TOUGH',nm)
    nm=re.sub(r'(?i)\bdc\b','DC',nm); nm=re.sub(r'\s+\d+m\d\s*$','',nm)
    if not n and sku.upper() not in nm.upper(): nm=f'{nm} ({sku})'
    return nm

def parse_our_accessories():
    """AMT site: search each Amit accessory by its model code."""
    products=[]; seen=set()
    for a in AMIT_ACCESSORIES:
        url=AMT_SEARCH_URL.format(q=requests.utils.quote(a['sku']))
        log.info(f'[Our Site] accessory {a["sku"]}: {url}')
        html=zenrows_js(url,wait=8000) or zenrows_js(url,wait=15000)
        if not html: continue
        hits=[p for p in _amt_items(html) if acc_key(p['name'],p['url'])==a['sku'] and not p['discontinued']]
        if not hits:
            for pu in a.get('amt_urls',[]):
                pg=zenrows_js(pu,wait=8000)
                hp=_amt_product_page(pg,pu) if pg else None
                if hp: hits=[hp]; log.info(f'[Our Site] accessory {a["sku"]}: product page {pu}'); break
        if not hits:
            log.warning(f'[Our Site] accessory {a["sku"]}: not found'); continue
        h=hits[0]
        if h['url'] in seen: continue
        seen.add(h['url'])
        # AMT shows some accessories with an Arabic name; use the English name from the page link instead
        nm=tidy_name(h['name'])
        if any('\u0600'<=c<='\u06FF' for c in nm): nm=_acc_english_name(nm,h['url'],a['sku'])
        products.append({'name':nm,'price':h['price'],'availability':h['availability'],
                         'url':h['url'],'sku':a['sku']})
        log.info(f'[Our Site] accessory {a["sku"]}: {h["name"][:60]} | {h["price"]} | {h["availability"]}')
    log.info(f'[Our Site] accessories: {len(products)}'); return products

def parse_qomra(pt):
    url_config=URLS[pt]['qomra']; val=validator_for(pt)
    base_urls=url_config if isinstance(url_config,list) else [url_config]
    products=[]; seen=set()
    for base in base_urls:
        page=1
        while page<=20:
            url=f"{base}&page={page}" if page>1 else base
            log.info(f'[Qomra] page {page}')
            html=zenrows_js(url,wait=15000)
            if html:
                test=BeautifulSoup(html,'lxml')
                if not test.select('custom-salla-product-card,s-product-card-entry,[data-product-id]'):
                    log.info('[Qomra] retrying with wait=12000 + scroll')
                    html=zenrows_js(url,wait=12000,scroll=True)
                    if html:
                        test2=BeautifulSoup(html,'lxml')
                        if not test2.select('custom-salla-product-card,s-product-card-entry,[data-product-id]'):
                            log.info('[Qomra] retrying with wait=15000')
                            html=zenrows_js(url,wait=15000)
            if not html: break
            results=salla_parse(html,'https://qomra.pro','Qomra',val)
            new=[p for p in results if p['url'] not in seen]
            for p in new: seen.add(p['url'])
            products.extend(new)
            log.info(f'[Qomra] page {page}: {len(new)} new items (total {len(products)})')
            if not new: break
            page+=1
    log.info(f'[Qomra] {pt}: {len(products)}'); return products

def parse_mestores(pt):
    base=URLS[pt]['mestores'].format(page=1); val=validator_for(pt)
    products=[]; seen=set()
    # Me Stores uses infinite scroll but also supports ?page=N
    # Fetch page=1 (with scroll) and page=2 to catch all products
    pages_to_fetch=[base, base.replace('page=1','page=2')]
    for page_num, page_url in enumerate(pages_to_fetch, 1):
        log.info(f'[Me Stores] page {page_num}')
        html=zenrows_js(page_url,wait=15000,scroll=True)
        if not html:
            html=zenrows_js(page_url,wait=20000)
        if not html:
            continue
        soup=BeautifulSoup(html,'lxml')
        # Bucket U: accept slug-only product URLs like /en_sa/sony-fx2-full-frame-cinema-line-camera
        _CAT={'cameras','lenses','cameras-accessories','en_sa','search','catalogsearch','result'}
        def _ms_prod(href):
            m=re.search(r'/en_sa/([a-z0-9-]+)/?$',href)
            if not m: return False
            sl=m.group(1)
            if sl in _CAT: return False
            if re.search(r'-\d+$',sl): return True
            return sl.count('-')>=3
        anchors=soup.select('a[href*="/en_sa/"]')
        anchors=[a for a in anchors if _ms_prod(a.get('href',''))]
        if not anchors:
            anchors=[a for a in soup.select('a[href]') if _ms_prod(a.get('href',''))]
        log.info(f'[Me Stores] found {len(anchors)} anchors on page {page_num}')
        if not anchors:
            if page_num==1:
                body=soup.find('body'); log.warning(f'[Me Stores] snippet: {str(body)[:200] if body else ""}')
            break
        nf=0; nrej=0
        for a in anchors:
            try:
                link=a.get('href','').strip()
                if not link.startswith('http'): link='https://mestores.com'+link
                if link in ('https://mestores.com','https://mestores.com/en_sa'): continue
                if link in seen: continue
                seen.add(link)
                name=''; bl=0
                for img in a.select('img[alt]'):
                    alt=img.get('alt','').strip()
                    if alt.lower() in ('tabby','tamara','sar','') or len(alt)<10: continue
                    if len(alt)>bl: name=alt; bl=len(alt)
                if not name:
                    for el in a.select('h1,h2,h3,h4,p,[class*="name"],[class*="title"]'):
                        t=el.get_text(strip=True)
                        if len(t)>10: name=t; break
                if not name: continue
                # P0.C: join all pipe segments (preserves SKU, color, kit)
                if '|' in name: name = ' '.join(seg.strip() for seg in name.split('|') if seg.strip())
                # P2.I: split bundles before validation — handle ' + ', 'free gift', 'with'
                for sep_pat in [r'\s+\+\s+', r'free\s+gift', r'\bفلاش\b']:
                    name = re.split(sep_pat, name, maxsplit=1, flags=re.IGNORECASE)[0].strip()
                name=fix_arabic(name,link,val)
                if not val(name):
                    nrej+=1
                    log.info(f'[Me Stores] REJECTED ({pt}): "{name[:80]}"')
                    continue
                pe=a.select_one('[class*="priceAmount"],[class*="priceValue"]')
                price=pparse(tr_east(pe.get_text(strip=True))) if pe else None
                if not price:
                    for el in a.select('span'):
                        p=pparse(tr_east(el.get_text(strip=True)))
                        if p and p>100: price=p; break
                avail=detect_avail(a)
                products.append({'name':name,'price':price,'availability':avail,'url':link}); nf+=1
            except Exception as e: log.debug(f'[Me Stores] {e}')
        log.info(f'[Me Stores] found {nf} new valid on page {page_num}, {nrej} rejected')
        # If page 2 returns 0 new items, stop
        if nf==0 and page_num>1: break
    # For cameras only: also scrape cinema/professional cameras via search
    # FX2, FX3, FX6 etc. don't appear in the regular cameras category
    if pt == 'cameras':
        cinema_queries = ['sony fx cinema camera', 'sony ilme cinema']
        for q in cinema_queries:
            from urllib.parse import quote as _q
            search_url = f'https://mestores.com/en_sa/?q={_q(q)}'
            try:
                html = zenrows_js(search_url, wait=12000, scroll=True)
                if not html: continue
                soup = BeautifulSoup(html, 'lxml')
                anchors = [a for a in soup.select('a[href*="/en_sa/"]') if _ms_prod(a.get('href',''))]
                for a in anchors:
                    link = a.get('href','').strip()
                    if not link.startswith('http'): link = 'https://mestores.com' + link
                    if link in seen: continue
                    seen.add(link)
                    name = ''
                    for img in a.select('img[alt]'):
                        alt = img.get('alt','').strip()
                        if len(alt) >= 10: name = alt; break
                    if not name:
                        for el in a.select('h1,h2,h3,h4,[class*="name"]'):
                            t = el.get_text(strip=True)
                            if len(t) > 10: name = t; break
                    if not name: continue
                    name = fix_arabic(name, link, val)
                    if not val(name): continue
                    pe = a.select_one('[class*="priceAmount"],[class*="priceValue"]')
                    price = pparse(tr_east(pe.get_text(strip=True))) if pe else None
                    avail = detect_avail(a)
                    products.append({'name':name,'price':price,'availability':avail,'url':link})
                    log.info(f'[Me Stores] cinema extra: {name[:60]}')
            except Exception as e:
                log.debug(f'[Me Stores] cinema search error: {e}')
    log.info(f'[Me Stores] {pt}: {len(products)}'); return products

def parse_abdulwahed(pt):
    val=validator_for(pt)
    products=[]; seen=set()
    log.info(f'[Abdulwahed] scraping via Algolia API ({pt})')
    import requests as _req, json as _json
    ALGOLIA_APP='QI4QSAFMI5'
    ALGOLIA_KEY='91acdea4c087cd14670e501fb6e9aa5b'
    INDEX='abd2_live_en_products'
    alg_headers={'X-Algolia-Application-Id':ALGOLIA_APP,'X-Algolia-API-Key':ALGOLIA_KEY,'Content-Type':'application/json'}
    # Category-based browse: reliable, no keyword noise
    # Level2 categories for Sony cameras and lenses
    cat_filters = {
        'cameras': [
            'Photography /// All Cameras /// Digital Cameras',
            'Photography /// All Cameras /// Cinema Cameras',
            'Photography /// All Cameras /// Video Cameras',
        ],
        'lenses': [
            'Photography /// Lenses',
            'Photography /// Lenses /// Prime Lenses',
            'Photography /// Lenses /// Zoom Lenses',
        ],
    }
    # Also do keyword search for Sony brand items not in standard categories
    kw_queries = {
        'lenses': ['sony fe lens','sony lens','sony sel','sony zeiss'],
        'cameras': ['sony alpha','sony ilce','sony zv','sony fx camera','sony rx'],
        'accessories': ACC_QUERIES,
    }
    all_queries = [('cat', f) for f in cat_filters.get(pt,[])] +                   [('kw', q) for q in kw_queries.get(pt,[])]
    for qtype, q in all_queries:
        try:
            for page in range(0, 5):
                if qtype == 'cat':
                    body={'query':'sony','hitsPerPage':50,'page':page,
                          'attributesToRetrieve':['name','url','sku','price'],
                          'facetFilters':[f'categories.level2:{q}']}
                else:
                    body={'query':q,'hitsPerPage':50,'page':page,
                          'attributesToRetrieve':['name','url','sku','price'],
                          'facetFilters':['categories.level1:Brands /// Sony']}
                r = _req.post(f'https://{ALGOLIA_APP}-dsn.algolia.net/1/indexes/{INDEX}/query',
                              headers=alg_headers, json=body, timeout=15)
                if r.status_code != 200: break
                hits = _json.loads(r.text).get('hits',[])
                if not hits: break
                for h in hits:
                    name = h.get('name','').strip()
                    if not name or len(name)<5: continue
                    if 'sony' not in name.lower(): continue
                    for sep_pat in [r'\s+\+\s+', r'free\s+gift']:
                        name = re.split(sep_pat, name, maxsplit=1, flags=re.IGNORECASE)[0].strip()
                    sku = h.get('sku','') or h.get('objectID','')
                    link = h.get('url','')
                    if link: link=link.replace('https://abdulwahed.com/','https://www.abdulwahed.com/')
                    key = sku or name
                    if key in seen: continue
                    seen.add(key)
                    name = fix_arabic(name, link, val)
                    if not val(name): continue
                    price_data = h.get('price',{}).get('SAR',{})
                    price = price_data.get('default') or price_data.get('default_original')
                    try: price = float(price) if price else None
                    except: price = None
                    products.append({'name':name,'price':price,'availability':'In Stock','url':link})
                if len(hits)<50: break
        except Exception as e:
            log.debug(f'[Abdulwahed] {q} error: {e}')
        time.sleep(0.2)
    log.info(f'[Abdulwahed] {pt}: {len(products)}'); return products

def parse_amazon(pt):
    base=URLS[pt]['amazon']; val=validator_for(pt)
    products=[]; seen=set(); page=1
    while page<=15:
        url=f"{base}&page={page}" if page>1 else base
        log.info(f'[Amazon SA] page {page}')
        html=zenrows_std(url)
        if not html: break
        soup=BeautifulSoup(html,'lxml')
        items=[i for i in soup.select('[data-component-type="s-search-result"]') if i.get('data-asin')]
        log.info(f'[Amazon SA] found {len(items)} items p{page}')
        if not items:
            body=soup.find('body'); log.warning(f'[Amazon SA] snippet: {str(body)[:300] if body else html[:300]}')
            break
        nf=0
        for item in items:
            try:
                ne=(item.select_one('.a-size-medium.a-color-base.a-text-normal') or
                    item.select_one('.a-size-base-plus.a-color-base.a-text-normal') or
                    item.select_one('h2 a span') or item.select_one('h2'))
                if not ne: continue
                name=ne.get_text(strip=True)
                if not name or len(name)<5: continue
                # Must be Sony brand — check name, brand row, or full item text
                brand_el=item.select_one('.a-row.a-size-base.a-color-secondary span')
                brand_text=(brand_el.get_text().lower() if brand_el else '')
                item_text=item.get_text().lower()
                if 'sony' not in name.lower() and 'sony' not in brand_text and 'sony' not in item_text[:200]:
                    continue
                pw=item.select_one('.a-price-whole'); pf=item.select_one('.a-price-fraction')
                price=None
                if pw:
                    ps=pw.get_text(strip=True).replace(',','').replace('.','')
                    ps+='.'+pf.get_text(strip=True) if pf else '.00'
                    try: price=float(ps)
                    except: pass
                avail='Out of Stock' if not price else 'In Stock'
                if 'currently unavailable' in item_text or 'out of stock' in item_text:
                    avail='Out of Stock'
                if not price:
                    # No buy box ("No featured offers available SAR 7,259.03 (2 new offers)"): other sellers only.
                    # Keep their lowest price for the sheet, but the item stays Out of Stock, so it never
                    # counts as the cheapest in-stock offer or triggers an alert.
                    mo=re.search(r'no featured offers available\s*(?:sar|ر\.?س\.?)\s*([\d,]+(?:\.\d+)?)',re.sub(r'\s+',' ',item.get_text(' ',strip=True)).lower())
                    if mo:
                        try: price=float(mo.group(1).replace(',',''))
                        except: price=None
                    avail='Out of Stock'
                le=item.select_one('h2 a'); href=le.get('href','') if le else ''
                if '/dp/' in href:
                    asin=href.split('/dp/')[1].split('/')[0]
                    link=f'https://www.amazon.sa/dp/{asin}'
                else:
                    asin=item.get('data-asin','')
                    link=f'https://www.amazon.sa/dp/{asin}' if asin else ''
                if not link or link in seen: continue
                seen.add(link)
                if page==1 and nf<5: log.info(f'[Amazon SA] candidate: {name[:80]}')
                name=fix_arabic(name,link,val)
                if not val(name):
                    if page==1 and nf<3: log.info(f'[Amazon SA] REJECTED: {name[:80]}')
                    continue
                if not name.lower().startswith('sony'): name='Sony '+name
                products.append({'name':name,'price':price,'availability':avail,'url':link}); nf+=1
            except Exception as e: log.debug(f'[Amazon SA] {e}')
        nxt=soup.select_one('.s-pagination-next:not(.s-pagination-disabled)')
        if not nxt: break
        page+=1; time.sleep(2)
    log.info(f'[Amazon SA] {pt}: {len(products)}'); return products

def parse_noon(pt):
    base=URLS[pt]['noon']; val=validator_for(pt)
    products=[]; seen=set(); page=1
    while page<=10:
        url=f"{base}&p={page}" if page>1 else base
        log.info(f'[Noon] page {page}')
        # Noon: use internal catalog API via plain ZenRows proxy (no JS render needed for API)
        _nq=requests.utils.quote(base) if pt=='accessories' else 'sony'
        _cat_url=f"https://www.noon.com/api/v1/u/catalog/?q={_nq}&limit=50&page={page}"
        _noon_headers=json.dumps({
            'x-noon-channel':'WEB','x-noon-locale':'en-sa',
            'Accept':'application/json','Referer':'https://www.noon.com/saudi-en/'
        })
        p_noon={'apikey':ZENROWS_KEY,'url':_cat_url,'antibot':'true',
                'premium_proxy':'true','proxy_country':'sa',
                'custom_headers':_noon_headers}
        html=None
        for _a in range(3):
            try:
                resp=requests.get('https://api.zenrows.com/v1/',params=p_noon,timeout=60)
                if resp.status_code in [200,201]:
                    html=resp.text; break
                log.warning(f'[Noon] API attempt {_a+1}: {resp.status_code} {resp.text[:100]}')
            except Exception as e:
                log.warning(f'[Noon] API attempt {_a+1}: {e}')
            time.sleep(5)
        if not html:
            log.warning(f'[Noon] API page {page}: no response')
            break
        # Parse JSON response
        try:
            _data=json.loads(html)
        except Exception:
            log.warning(f'[Noon] API page {page}: not JSON — snippet: {html[:200]}')
            break
        _hits=(_data.get('hits') or _data.get('data',{}).get('hits') or
               _data.get('result',{}).get('hits') or [])
        log.info(f'[Noon] API page {page}: {len(_hits)} hits')
        if not _hits:
            log.warning(f'[Noon] API page {page}: empty — keys: {list(_data.keys())}')
            break
        # Convert API hits to product dicts (skip HTML scraping entirely)
        for hit in _hits:
            try:
                name=(hit.get('name') or hit.get('title') or '').strip()
                price_raw=hit.get('price',{})
                price=pparse(str(price_raw.get('value') or price_raw.get('now') or price_raw or ''))
                link='https://www.noon.com'+hit.get('url','') if hit.get('url','').startswith('/') else hit.get('url','')
                avail=hit.get('in_stock',True)
                if not name or not val(name): continue
                name=fix_arabic(name,link,val)
                if not val(name): continue
                if link in seen: continue
                seen.add(link)
                if not price or price<100: continue
                products.append({'name':name,'price':price,'availability':'In Stock' if avail else 'Out of Stock','url':link})
                nf+=1
            except Exception as _e:
                log.warning(f'[Noon] hit parse error: {_e}')
        log.info(f'[Noon] p{page}: {nf} valid items (total {len(products)})')
        _total=_data.get('total') or _data.get('data',{}).get('total') or 0
        if len(products)>=_total or len(_hits)<50: break
        page+=1; continue  # skip the items loop below
        items=(soup.select('[data-qa="product-block"]') or
               soup.select('[class*="ProductBlock"]') or
               soup.select('[class*="product-block"]') or
               soup.select('[class*="productContainer"]') or
               [a.find_parent('div') for a in soup.select('a[href*="/p/"]') if a.find_parent('div')])
        seen_ids=set(); unique=[]
        for it in items:
            if id(it) not in seen_ids: seen_ids.add(id(it)); unique.append(it)
        items=unique
        log.info(f'[Noon] found {len(items)} items p{page}')
        if not items:
            body=soup.find('body'); log.warning(f'[Noon] snippet: {str(body)[:300] if body else html[:300]}')
            break
        nf=0
        for item in items:
            try:
                ne=(item.select_one('[data-qa="product-name"]') or item.select_one('[class*="productTitle"]') or
                    item.select_one('[class*="product-title"]') or item.select_one('[class*="name"]') or
                    item.select_one('h3') or item.select_one('h2'))
                le=item.select_one('a[href*="/p/"]') or item.select_one('a[href]')
                if not ne or not le: continue
                name=ne.get_text(strip=True)
                link=le.get('href','')
                if not link.startswith('http'): link='https://www.noon.com'+link
                if link in seen: continue
                seen.add(link)
                if nf<3: log.info(f'[Noon] candidate: {name[:80]}')
                if 'sony' not in norm(name): continue
                name=fix_arabic(name,link,val)
                if not val(name): continue
                price=None
                for sel in ['[data-qa="price-amount"]','[class*="priceNow"]','[class*="selling-price"]','[class*="sellingPrice"]','[class*="price-now"]']:
                    pe=item.select_one(sel)
                    if pe:
                        price=pparse(tr_east(pe.get_text(strip=True)))
                        if price and price>100: break
                if not price:
                    for el in item.select('span,strong'):
                        txt=tr_east(el.get_text(strip=True)).replace(',','').strip()
                        if re.match(r'^\d{3,5}$',txt):
                            p=pparse(txt)
                            if p and 100<p<100000: price=p; break
                avail=detect_avail(item)
                products.append({'name':name,'price':price,'availability':avail,'url':link}); nf+=1
            except Exception as e: log.debug(f'[Noon] {e}')
        nxt=soup.select_one('[aria-label="Next"],[class*="nextPage"],[class*="next-page"]')
        if not nxt or nf==0: break
        page+=1; time.sleep(2)
    log.info(f'[Noon] {pt}: {len(products)}'); return products

def parse_cameramix(pt):
    # For lenses: use /Sony page (all-brands lenses page has no Sony filter)
    # For cameras: use /Sony page, stop when no new cameras found
    if pt=='lenses':
        base='https://www.cameramix.com/Sony'
    else:
        base=URLS[pt]['cameramix']
    val=validator_for(pt)
    products=[]; seen=set(); page=1
    while page<=20:
        url=(f"{base}{'&' if '?' in base else '?'}page={page}") if page>1 else base
        log.info(f'[CameraMix] page {page}')
        html=zenrows_std(url)
        if not html: break
        results=opencart_parse(html,'https://www.cameramix.com','CameraMix',val)
        if not results and page==1:
            log.info('[CameraMix] 0 items p1, retrying with JS render')
            html=zenrows_js(url,wait=8000)
            if html: results=opencart_parse(html,'https://www.cameramix.com','CameraMix',val)
        new=[p for p in results if p['url'] not in seen]
        for p in new: seen.add(p['url'])
        products.extend(new)
        if not html: break
        soup=BeautifulSoup(html,'lxml')
        nxt=soup.select_one('ul.pagination li.active + li a,[aria-label="Next"]')
        if not nxt: break
        # For cameras: don't stop early based on 0 new — pages may have lenses mixed in
        # Stop only at page 7 if still no new cameras (exhausted search depth)
        if not new and page >= 7: break
        page+=1; time.sleep(1.5)
    # For cameras: also search for cinema/FX cameras not in the main Sony brand page
    if pt == 'cameras':
        for search_term in ['sony fx2', 'sony fx3', 'sony fx6', 'sony fx9', 'sony fx30',
                              'sony rx1r', 'sony rx100', 'sony rx10']:
            try:
                search_url = f'https://www.cameramix.com/index.php?route=product/search&search={search_term.replace(" ","+")}'
                html2 = zenrows_std(search_url)
                if not html2: html2 = zenrows_js(search_url, wait=8000)
                if not html2: continue
                results2 = opencart_parse(html2, 'https://www.cameramix.com', 'CameraMix', val)
                for p in results2:
                    if p['url'] not in seen:
                        seen.add(p['url']); products.append(p)
                        log.info(f'[CameraMix] cinema extra ({search_term}): {p["name"][:60]}')
            except Exception as e:
                log.debug(f'[CameraMix] cinema search error: {e}')
    log.info(f'[CameraMix] {pt}: {len(products)}'); return products

def parse_pclub(pt):
    base=URLS[pt]['pclub']; val=validator_for(pt)
    products=[]; seen=set()
    log.info(f'[PClub] page 1')
    html=zenrows_js(base,wait=8000)
    if html:
        results=opencart_parse(html,'https://pclub.com.sa','PClub',val)
        for p in results:
            if p['url'] not in seen:
                seen.add(p['url']); products.append(p)
    # For cameras: also search for cinema/FX cameras not in the main Sony category page
    if pt == 'cameras':
        for search_term in ['sony fx2', 'sony fx3', 'sony fx6', 'sony fx9', 'sony fx30',
                              'sony rx1r', 'sony rx100', 'sony rx10']:
            try:
                search_url = f'https://pclub.com.sa/index.php?route=product/search&search={search_term.replace(" ","+")}&limit=25'
                # plain_get always fails from GitHub Actions (blocked)
                # go straight to ZenRows
                html2 = zenrows_js(search_url, wait=8000)
                if not html2: continue
                results2 = opencart_parse(html2, 'https://pclub.com.sa', 'PClub', val)
                for p in results2:
                    if p['url'] not in seen:
                        seen.add(p['url']); products.append(p)
                        log.info(f'[PClub] cinema extra ({search_term}): {p["name"][:60]}')
            except Exception as e:
                log.debug(f'[PClub] cinema search error: {e}')
    log.info(f'[PClub] {pt}: {len(products)}'); return products

def parse_camtime(pt):
    base=URLS[pt]['camtime']; val=validator_for(pt)
    products=[]; seen=set(); page=1
    while page<=10:
        sep='&' if '?' in base else '?'
        url=base if page==1 else f"{base}{sep}page={page}"
        log.info(f'[CamTime] page {page}')
        if pt=='lenses':
            # Parent lenses category works with plain HTTP (OpenCart structure)
            html=plain(url,ssl=False)
            if not html: html=zenrows_js(url,wait=8000)
            if not html: break
            results=opencart_parse(html,'https://camtime.sa','CamTime',val)
        else:
            # CamTime cameras page works with plain HTTP (OpenCart)
            html=plain(url,ssl=False)
            if not html: html=zenrows_js(url,wait=8000)
            if not html: break
            results=opencart_parse(html,'https://camtime.sa','CamTime',val)
        new=[p for p in results if p['url'] not in seen]
        for p in new: seen.add(p['url'])
        products.extend(new)
        if not new: break
        soup=BeautifulSoup(html,'lxml')
        nxt=soup.select_one('ul.pagination li.active + li a,[aria-label="Next"]')
        if not nxt: break
        page+=1; time.sleep(1.5)
    log.info(f'[CamTime] {pt}: {len(products)}'); return products

def parse_alamcam(pt):
    base=URLS[pt]['alamcam']; val=validator_for(pt)
    products=[]; seen=set(); page=1
    while page<=10:
        sep='&' if '?' in base else '?'
        url=base if page==1 else f"{base}{sep}page={page}"
        log.info(f'[AlamCam] page {page}')
        html=plain(url)
        if not html: html=zenrows_js(url,wait=8000)
        if not html: break
        soup=BeautifulSoup(html,'lxml')
        items=(soup.select('.product-layout,.product-thumb') or soup.select('.product-item') or soup.select('[class*="product-card"]'))
        items=[i for i in items if i.select_one('a[href]')]
        log.info(f'[AlamCam] found {len(items)} items p{page}')
        if not items:
            body=soup.find('body'); log.warning(f'[AlamCam] snippet: {str(body)[:300] if body else ""}')
            break
        seen_u=set(); deduped=[]
        for item in items:
            a=item.select_one('a[href*="alamcam"]') or item.select_one('a[href^="/"]')
            href=a.get('href','') if a else ''
            if href and href not in seen_u: seen_u.add(href); deduped.append(item)
        items=deduped if deduped else items
        nf=0; logged=0
        for item in items:
            try:
                ne=(item.select_one('.caption h4 a') or item.select_one('h4 a') or
                    item.select_one('h3 a') or item.select_one('.name a') or item.select_one('a'))
                if not ne: continue
                name=ne.get_text(strip=True)
                link=ne.get('href','') if ne.name=='a' else ''
                if not link:
                    la=item.select_one('a[href]'); link=la.get('href','') if la else ''
                if not link: continue
                if not link.startswith('http'): link='https://alamcam.sa'+link
                if link in seen: continue
                seen.add(link)
                if logged<3: log.info(f'[AlamCam] candidate: {name[:80]}'); logged+=1
                if 'sony' not in norm(name): continue
                # For lenses: require Sony as brand, not just "for Sony E-Mount"
                if pt=='lenses':
                    n=norm(name)
                    if not n.startswith('sony') and not any(s in n for s in ['sony fe','sony e ','sony g ','sony sel','vario-tessar']):
                        continue
                name=fix_arabic(name,link,val)
                if not val(name): continue
                pe=item.select_one('.price-new,.price-normal,.price')
                price=pparse(tr_east(pe.get_text(strip=True))) if pe else None
                avail=detect_avail(item)
                products.append({'name':name,'price':price,'availability':avail,'url':link}); nf+=1
            except Exception as e: log.debug(f'[AlamCam] {e}')
        log.info(f'[AlamCam] p{page}: {nf} Sony products')
        nxt=soup.select_one('ul.pagination li.active + li a,[aria-label="Next"],.next a')
        if not nxt: break
        page+=1; time.sleep(1.5)
    log.info(f'[AlamCam] {pt}: {len(products)}'); return products

def parse_camerabox(pt):
    url_config=URLS[pt]['camerabox']; val=validator_for(pt)
    base_urls=url_config if isinstance(url_config,list) else [url_config]
    products=[]; seen=set()
    for base in base_urls:
        page=1
        while page<=5:
            url=f'{base}?page={page}' if page>1 else base
            log.info(f'[CameraBox] p{page}: {url}')
            try:
                html=zenrows_js(url,wait=8000,scroll=True)
                if html:
                    results=salla_parse(html,'https://camerabox.com.sa','CameraBox',val)
                    if not results and page==1:
                        log.info('[CameraBox] retrying with wait=15000')
                        html=zenrows_js(url,wait=15000,scroll=True)
                        if html: results=salla_parse(html,'https://camerabox.com.sa','CameraBox',val)
                    new=[p for p in results if p['url'] not in seen]
                    for p in new: seen.add(p['url'])
                    products.extend(new)
                    for p in results[:3]: log.info(f'[CameraBox] candidate: {p["name"][:70]}')
                    log.info(f'[CameraBox] returning {len(new)} valid items')
                    if not new: break
                else:
                    break
            except Exception as e: log.error(f'[CameraBox] {e}'); break
            page+=1; time.sleep(2)
    log.info(f'[CameraBox] {pt}: {len(products)}'); return products

# ── Matching ──────────────────────────────────────────────────────────────────
def focal(n):
    # "100-400mm", and the slug form "100 400mm" (first number smaller than the second)
    m=re.search(r'(\d+)\s*-\s*(\d+)\s*mm',n,re.I)
    if m: return (int(m.group(1)),int(m.group(2)))
    m=re.search(r'(?<![\d.])(\d{1,3})\s+(\d{2,4})\s*mm',n,re.I)
    if m and int(m.group(1))<int(m.group(2)): return (int(m.group(1)),int(m.group(2)))
    m=re.search(r'(\d+)\s*mm',n,re.I)
    return (int(m.group(1)),int(m.group(1))) if m else None

_SKU_RE=re.compile(r'\bsel[a-z]?\d[a-z0-9]*\b|\bselp\d[a-z0-9]*\b|\bselc\d[a-z0-9]*\b')
def aperture(n):
    """Widest aperture as a float, e.g. 'f/2.8' 2.8, 'F4 5' (slug for F4.5) 4.5, 'f_1_8' 1.8.
    Sony model codes (SEL85F14GM) are skipped so their digits aren't read as f/14."""
    n=_SKU_RE.sub(' ',n.lower())
    m=re.search(r'(?<![a-z])f[\s/_]*(\d{1,2})(?:[.,_](\d))?(?:\s+(\d)(?=\s|$))?',n)
    if not m:
        m=re.search(r'(?<![a-z])t\s*(\d)(?:[.,_](\d))?',n)   # cinema T-stop
        if not m: return None
        return float(m.group(1)+'.'+(m.group(2) or '0'))
    whole=m.group(1); dec=m.group(2) or m.group(3)
    if not dec and len(whole)==2 and whole[0] in '1234' and whole not in ('11','16','22'):
        whole,dec=whole[0],whole[1]          # 'f28' written without a dot = f/2.8
    return float(whole+'.'+(dec or '0'))

_OTHER_BRAND_RE=re.compile(r'\b(canon|nikon|nikkor|fujifilm|fuji|fujinon|samyang|rokinon|sigma|tamron|viltrox|tokina|'
    r'7artisans|ttartisan|laowa|meike|yongnuo|irix|voigtlander|batis|loxia|sirui|panasonic|lumix|olympus|leica|'
    r'hasselblad|pentax|zhongyi|mitakon|kamlan|brightin|pergear|venus optics|dzofilm|dulens)\b|'
    r'كانون|نيكون|سيجما|تامرون|فوجي|ساميانج')
_OTHER_MOUNT_RE=re.compile(r'\b(ef|ef-s|ef-m|rf|rf-s|x[\s-]?mount|z[\s-]?mount|l[\s-]?mount|m43|mft|micro four thirds)\b|'
    r'for (fuji|fujifilm|canon|nikon)|nikon z|fujifilm x\b')
_LENS_GEN_RE=re.compile(r'\b(ii|iii|mark\s*(ii|2)|mk\s*(ii|2)|mkii|gm\s*2|gm2|g2|ver\.?\s*2|version\s*2)\b')
_CINE_RE=re.compile(r'\bfe\s*c\b|\bcinema\b|\bcine\b|(?<![a-z0-9])t\s*\d(?:[.,]\d)?(?![a-z0-9])')
_ZEISS_RE=re.compile(r'\b(za|zeiss|vario-tessar|sonnar|planar|distagon)\b')
_GM_RE=re.compile(r'\bgm\d?\b|g master|جي ماستر')
_G_RE=re.compile(r'\bg\b')

def _brand_conflict(na,nb):
    """Our list is Sony lenses: a lens of another brand, or one made for another mount, is never the same item."""
    for x,y in ((na,nb),(nb,na)):
        if not _OTHER_BRAND_RE.search(x) and not _OTHER_MOUNT_RE.search(x):
            if _OTHER_BRAND_RE.search(y) or _OTHER_MOUNT_RE.search(y): return True
    return False

def lens_score(a,b):
    na,nb=norm(a),norm(b); fa,fb=focal(na),focal(nb)
    if not fa or not fb or fa!=fb: return 0
    if _brand_conflict(na,nb): return 0
    # Same Sony model code on both sides = same lens; two different codes = different lenses
    ca={c.split('/')[0] for c in _SKU_RE.findall(na.replace('-',''))}
    cb={c.split('/')[0] for c in _SKU_RE.findall(nb.replace('-',''))}
    if ca and cb: return 200 if ca&cb else 0
    aa,ab=aperture(na),aperture(nb)
    if aa and ab and abs(aa-ab)>=0.05:
        # one side may lack the decimal (f/4 vs f/4.5 from a slug); only whole-number clashes are certain
        if int(aa)!=int(ab) or (aa!=int(aa) and ab!=int(ab)): return 0
    if bool(_LENS_GEN_RE.search(na))!=bool(_LENS_GEN_RE.search(nb)): return 0   # GM vs GM II, OSS vs OSS II
    if bool(_CINE_RE.search(na))!=bool(_CINE_RE.search(nb)): return 0         # FE C 16-35 T3.1 vs stills 16-35
    if bool(_ZEISS_RE.search(na))!=bool(_ZEISS_RE.search(nb)): return 0       # Zeiss ZA vs G/GM of the same focal
    ga,gb=bool(_GM_RE.search(na)),bool(_GM_RE.search(nb))
    if (ga and not gb and _G_RE.search(nb)) or (gb and not ga and _G_RE.search(na)): return 0  # G vs GM
    if ('macro' in na and 'stf' in nb) or ('stf' in na and 'macro' in nb): return 0
    if fa==(100,100):   # FE 100mm F2.8 STF GM vs FE 100mm F2.8 Macro GM: the name has to say which
        ta={k for k in ('stf','macro') if k in na}; tb={k for k in ('stf','macro') if k in nb}
        if ta!=tb: return 0
    sc=80
    if aa and ab and abs(aa-ab)<0.1: sc+=30
    for mt in ['fe ','e-mount','e mount','a-mount']:
        if mt in na and mt in nb: sc+=25; break
    for s in ['g master','gm','g lens','zeiss']:
        if s in na and s in nb: sc+=15
    return sc

def models_match(ma,mb):
    if ma&mb: return True
    # P0.D: bare 'a7' matches ONLY 'a7' or 'a7<digit>', NOT a7r/a7s/a7c
    def _a7compat(token, other):
        if token!='a7': return False
        return any(o=='a7' or re.fullmatch(r'a7\d?',o) for o in other)
    if _a7compat('a7',mb) and 'a7' in ma: return True
    if _a7compat('a7',ma) and 'a7' in mb: return True
    # ILCE code cross-matching: ilce-7rm6 ↔ a7r6, ilce-7rm5 ↔ a7r5, etc.
    def ilce_to_model(s):
        m=re.match(r'ilce-7rm(\d)',s)          # ILCE-7RM5→a7r5 (has R)
        if m: return f'a7r{m.group(1)}'
        m=re.match(r'ilce-7sm(\d)',s)
        if m: return f'a7s{m.group(1)}'
        m=re.match(r'ilce-7cm(\d)',s)
        if m: return f'a7c{m.group(1)}'
        m=re.match(r'ilce-7m(\d)',s)             # ILCE-7M5→a75 (no R = bare a7)
        if m: return f'a7{m.group(1)}'
        if re.match(r'ilce-7cr',s): return 'a7cr'
        m=re.match(r'ilce-9m(\d)',s)  # P2.O(a): ilce-9m3 → a93
        if m: return f'a9{m.group(1)}'
        m=re.match(r'ilce-1m(\d)',s)   # P1.M: ilce-1m2 → a1gen2
        if m: return f'a1gen{m.group(1)}'
        return None
    for x in ma:
        eq=ilce_to_model(x)
        if eq and eq in mb: return True
    for x in mb:
        eq=ilce_to_model(x)
        if eq and eq in ma: return True
    # FX3 (ILME-FX3) and FX3A (ILME-FX3A) are two different items with their own SKUs: no cross-match
    return False

def cam_score(a,b):
    # Reject accessories that shouldn't reach the matcher (P1.G/H guard)
    if not is_camera(a) or not is_camera(b): return 0
    na,nb=norm(a),norm(b)

    def extract_models(n):
        # Normalize roman numerals to digits
        # Pre-roman normalization (P1.F/M/P, P2.N, P2.O.b/c)
        # Normalize ZVE10 (no hyphen — Amazon listing format)
        n=re.sub(r'\bzve(\d+)\b',r'zv-e\1',n)              # ZVE10 → zv-e10, ZVE1 → zv-e1
        n=re.sub(r'\bzv-e10m2k\b','zv-e10gen2',n)         # P1.P: glued form first
        n=re.sub(r'\bzv-1a\b','zv-1a',n)                   # ZV-1A is its own model
        n=re.sub(r'\bzv[\s_-]*1\b','zv-1',n)             # zv1/zv 1 → zv-1
        n=re.sub(r'\bzv[\s_-]*e10\b','zv-e10',n)         # zv e10 → zv-e10
        n=re.sub(r'\ba7c\s*-?\s*r\b','a7cr',n)           # P2.N: a7cr first
        n=re.sub(r'\ba7([rsc])m(\d)\b',r'a7\1\2',n)     # a7rm5→a7r5 etc
        n=re.sub(r'\ba7cm(\d)\b',r'a7c\1',n)             # a7cm2→a7c2
        # Gen tags BEFORE roman→digit
        n=re.sub(r'\bzv-1\s*m2\b','zv-1gen2',n)
        n=re.sub(r'\bzv-1\s*ii\b','zv-1gen2',n)           # before roman
        n=re.sub(r'\bzv-e10\s*m2k?\b','zv-e10gen2',n)     # ZV-E10M2K (P1.P)
        n=re.sub(r'\bzv-e10\s*ii\b','zv-e10gen2',n)
        n=re.sub(r'\bilce-1m2\b','a1gen2',n)              # P1.M
        n=re.sub(r'\ba1\s*m2\b','a1gen2',n)
        # Roman numerals — vi before iv before v
        n=re.sub(r'\bviii\b','8',n); n=re.sub(r'\bvii\b','7',n)
        n=re.sub(r'\bvi\b','6',n); n=re.sub(r'\biv\b','4',n)
        n=re.sub(r'\biii\b','3',n); n=re.sub(r'\bii\b','2',n)
        n=re.sub(r'\bv\b(?!\w)','5',n)
        # Post-roman gen forms
        n=re.sub(r'\bzv-1\s+2\b','zv-1gen2',n)
        n=re.sub(r'\bzv-1f\b','zv-1f',n)
        n=re.sub(r'\bzv-1\b(?!gen|f|\s*m?2)','zv-1gen1',n)
        n=re.sub(r'\bzv-e10\s+2\b','zv-e10gen2',n)
        n=re.sub(r'\bzv-e10\b(?!gen|\s*m?2)','zv-e10gen1',n)
        n=re.sub(r'\b(?:alpha\s*)?1\s+2\b','a1gen2',n)   # Alpha 1 II → 1 2
        n=re.sub(r'\ba1\s+2\b','a1gen2',n)
        n=re.sub(r'\ba1\b(?!gen|\s*m?2)','a1gen1',n)
        n=re.sub(r'\ba7c\b(?![\dr])','a7c1',n)            # bare a7c = gen1
        n=re.sub(r'\b(a6\d00)[ml]\b',r'\1',n)            # P2.O.b: a6600m→a6600
        n=re.sub(r'35\s*mm(?:\s*(?:full[-\s]?frame|sensor))?',' ',n)  # P2.K: strip sensor/full-frame 35mm in any order
        # Also handle when roman numerals are directly appended (a7v, a7iv, a7iii)
        n=re.sub(r'\ba7v\b','a75',n); n=re.sub(r'\ba7iv\b','a74',n)
        n=re.sub(r'\ba7iii\b','a73',n); n=re.sub(r'\ba7ii\b','a72',n)
        # "alpha a6400" → "a6400", "alpha 7" → "a7", handles both "alpha NNN" and "alpha aNNN"
        n=re.sub(r'\balpha\s+a?(\d)',r'a\1',n)
        # a7cm2/a7cii/a7c2 → a7c2
        n=re.sub(r'\ba7c\s*m?(\d)\b',r'a7c\1',n)
        n=re.sub(r'\ba7c\b(?!\d)','a7c1',n)
        # ── ZV normalization ─────────────────────────────────────────────────
        # Handle no-hyphen variants from URL slugs: "zv e10" → "zv-e10"
        n=re.sub(r'\bzv\s+e10\s*m2[k]?\b','zv-e10gen2',n)  # "zv e10m2k" → gen2
        n=re.sub(r'\bzv\s+e10\s+2\b','zv-e10gen2',n)        # "zv e10 2" → gen2
        n=re.sub(r'\bzv\s+e10\b','zv-e10',n)                # "zv e10" → "zv-e10"
        n=re.sub(r'\bzv\s+e1\b','zv-e1',n)                  # "zv e1" → "zv-e1"
        n=re.sub(r'\bzv\s+1\b','zv-1',n)                    # "zv 1" → "zv-1"
        # ZV-E10M2K / ZV-E10M2 = ZV-E10 gen2
        n=re.sub(r'\bzv-e10\s*m2[k]?\b','zv-e10gen2',n)
        # ZV-1 II and ZV-1M2 → zv-1gen2
        n=re.sub(r'\bzv-1\s*m2\b','zv-1gen2',n)
        n=re.sub(r'\bzv-1\s+2\b','zv-1gen2',n)
        # ZV-1F is its own model
        n=re.sub(r'\bzv-1f\b','zv-1f',n)
        # Bare ZV-1 (no suffix) → first gen
        n=re.sub(r'\bzv-1\b(?!gen|\s*[m\d])','zv-1gen1',n)
        # ZV-E10 II → zv-e10gen2
        n=re.sub(r'\bzv-e10\s*2\b','zv-e10gen2',n)
        n=re.sub(r'\bzv-e10\s+2\s','zv-e10gen2 ',n)
        # ZV-E10 / ZV-E10K (kit) → zv-e10gen1
        n=re.sub(r'\bzv-e10[klb]?\b','zv-e10gen1',n)
        models=set()
        # a7 letter variants WITH generation (a7r5, a7s3, a7c2)
        for m in re.finditer(r'\ba7([rsc])\s*(\d)\b',n): models.add(f'a7{m.group(1)}{m.group(2)}')
        # a7 + generation (a7 4, a7 5 etc — after roman numeral normalization)
        for m in re.finditer(r'\ba7\s+(\d)\b',n): models.add(f'a7{m.group(1)}')
        # a7V, a7IV written without space (common abbreviation)
        for m in re.finditer(r'\ba7([2-9])\b',n): models.add(f'a7{m.group(1)}')
        # bare a7 = wildcard matches any a7 generation
        if re.search(r'\ba7\b(?!\s*[rscm\d])',n): models.add('a7')
        # a9 models
        for m in re.finditer(r'\ba9\s*(\d?)\b',n): models.add('a9'+(m.group(1) or ''))
        # a6xxx models
        for m in re.finditer(r'\ba6[0-9]{3}[a-z]?\b',n): models.add(m.group(0))
        # P1.E: RX family extraction
        n_rx=re.sub(r'\bdsc[-\s]?rx','rx',n)
        for m in re.finditer(r'\brx(100|10|1r|1)\s*m?(\d)\b',n_rx): models.add(f'rx{m.group(1)}-{m.group(2)}')
        for m in re.finditer(r'\brx(100|10|1r|1)\b(?!\s*m?\d)',n_rx): models.add(f'rx{m.group(1)}')
        # a1 gen (P1.M)
        for tok in ('a1gen1','a1gen2'):
            if re.search(rf'\b{tok}\b',n): models.add(tok)
        if not any('a1gen' in m for m in models) and re.search(r'\ba1\b',n): models.add('a1gen1')
        # a7CR
        if re.search(r'\ba7cr\b',n): models.add('a7cr')
        if re.search(r'\bilce-7cr\b',n): models.add('a7cr')
        # ZV gen tokens (P1.F, P1.P)
        for m in re.finditer(r'\bzv-1gen\d\b',n): models.add(m.group(0))
        if re.search(r'\bzv-1f\b',n): models.add('zv-1f')
        for m in re.finditer(r'\bzv-e10gen\d\b',n): models.add(m.group(0))
        # ZV models (after normalization)
        for m in re.finditer(r'\bzv-1gen\d\b',n): models.add(m.group(0))
        if re.search(r'\bzv-1f\b',n): models.add('zv-1f')
        for m in re.finditer(r'\bzv-e10gen\d\b',n): models.add(m.group(0))
        for m in re.finditer(r'\bzv-[a-z]\w+\b',n):
            mv=m.group(0)
            if 'gen' not in mv: models.add(mv)  # other ZV models like zv-e1
        # ZV-1A is a specific model with a digit-letter suffix
        if re.search(r'\bzv-1a\b',n): models.add('zv-1a')
        # FX models (cinema line)
        # Normalize glued FX model names (e.g. FX3Full-Frame → FX3 Full-Frame)
        n=re.sub(r'\b(fx[23679])(full|frame|cinema|line|body)',r'\1 \2',n,flags=re.IGNORECASE)
        n=re.sub(r'\b(fx[23679])([a-z])',lambda m: m.group(1)+' '+m.group(2) if m.group(2) not in 'a0' else m.group(0), n)
        # P1.R: FX standalone token only — not inside NANOFX6, SmallRigFX6 etc
        for m in re.finditer(r'(?<![a-z0-9])fx([23679][a0]?)(?![a-z0-9])',n): models.add('fx'+m.group(1))
        for m in re.finditer(r'\bfx9\b',n): models.add('fx9')
        for m in re.finditer(r'\bpxw-\w+',n): models.add(m.group(0))
        # ILCE / ILME
        for m in re.finditer(r'\bilce-[\w-]+',n): models.add(m.group(0))
        for m in re.finditer(r'\bilme-[\w-]+',n): models.add(m.group(0))
        return models

    ma=extract_models(na); mb=extract_models(nb)
    if not ma or not mb:
        return min(70,len(set(na.split())&set(nb.split()))*15)
    if not models_match(ma,mb): return 0

    # Extract kit lens from name (e.g. "with 28-60mm", "with 16-50mm", "18-135mm lens")
    def kit_lens(n):
        # Normalize OSS II / OSS generation before focal extraction
        # Only tag with gen2 when explicit "OSS II" / "OSS 2" marker present.
        # Plain "OSS" or no OSS = no tag (matches both gens), so gen1 stores
        # (Amazon, CamTime, AlamCam) that just say "16-50mm Lens" still match.
        n_oss=n
        if re.search(r'16-50.*oss\s+2\b|16-50.*oss\s*ii\b|16-50.*oss\s*mark\s*2\b|pz\s*16-50.*ii\b|e pz 16-50.*ii\b|16-50mm\s+f[/\d\.\s-]+ii\b',n_oss):
            n_oss=re.sub(r'16-50\s*mm','16-50mm_gen2',n_oss)
        # No else — plain OSS or no-OSS stays untagged so it can match either gen
        # 28-70: "f/3.5-5.6 II" / "OSS II" is the new kit lens; an explicit "OSS" with no II is the older one
        if '_gen' not in n_oss:
            m70=re.search(r'28[-\s]70\s*mm([^,()|]{0,30})',n_oss)
            if m70:
                tail=m70.group(1)
                if re.search(r'\b(ii|2|mark\s*2|mk\s*2)\b',tail): n_oss=re.sub(r'28[-\s]70\s*mm','28-70mm_gen2',n_oss,count=1)
                elif re.search(r'\boss\b',tail): n_oss=re.sub(r'28[-\s]70\s*mm','28-70mm_gen1',n_oss,count=1)
        n=n_oss
        # Match focal range: 16-50mm or 16 50mm (slug-derived)
        m=re.search(r'(\d{2,3}[-\s]\d{2,3}\s*mm(?:_gen\d)?)',n)
        if m:
            raw=m.group(1).strip()
            fl=re.sub(r'(\d)\s+mm','\\1mm',raw)
            fl=re.sub(r'(\d)\s+(\d)','\\1-\\2',fl)
            fl=re.sub(r'mm\s+gen','mm_gen',fl)  # normalize spacing in gen tag
            has_lens_kw=any(x in n for x in ['with lens','with '+m.group(1)[:6],'kit','mm lens',' lens ',' oss',' gm',' g lens','full-frame','full frame'])
            after=n[n.find(m.group(1))+len(m.group(1)):]
            has_aperture=bool(re.search(r'^\s*f[/\s]?\d',after))
            if has_lens_kw or has_aperture:
                return fl
        # Single focal length with lens keyword
        m2=re.search(r'(\d{2,3}\s*mm)',n)
        if m2 and any(x in n for x in ['with lens','kit',' lens ',' gm ',' oss ']):
            return re.sub(r'\s+','',m2.group(1))
        # Focal range WITHOUT mm suffix: e.g. "with 16-50 lens kit", ILCE-7M3K suffix
        m3=re.search(r'(\d{2,3})[-\s](\d{2,3})(?!\s*mm)(?=\s*(lens|kit|oss|gm|zoom))',n)
        if m3: return f'{m3.group(1)}-{m3.group(2)}mm'
        # Trailing focal range at END of name = kit (e.g. ZV-E10M2K...16-50mm)
        m4=re.search(r'(\d{2,3}-\d{2,3}mm(?:_gen\d)?)\s*$',n)
        if m4: return m4.group(1)
        # ILCE…K suffix implies a kit (e.g. ILCE-7M3K = a7 III with 28-70mm)
        if re.search(r'\bilce-[\w]+k\b',n) and any(x in n for x in ['with','kit']): pass
        # SEL SKU → focal range (P2.K)
        _SEL={'sel2870':'28-70mm','selp1650':'16-50mm','sel1650':'16-50mm',
              'sel2860':'28-60mm','sel24105':'24-105mm','sel70200':'70-200mm'}
        for sel,fl in _SEL.items():
            if sel in n.replace('-','').replace(' ',''): return fl
        return None

    a_kit_lens=kit_lens(na); b_kit_lens=kit_lens(nb)
    def _is_body(n):
        if any(x in n for x in ['body only','body-only','(body only)','body (','camera body']): return True
        return bool(re.search(r'\bbody\b\s*$',n))   # §9.7
    a_body=_is_body(na); b_body=_is_body(nb)
    a_has_kit=bool(a_kit_lens)
    b_has_kit=bool(b_kit_lens)
    # "bare" name = no body/kit info at all (just model name, no lens or body-only)
    a_bare=not a_has_kit and not a_body
    b_bare=not b_has_kit and not b_body

    # HARD RULE: body-only vs kit = no match
    if a_body and b_has_kit: return 0
    if b_body and a_has_kit: return 0

    # HARD RULE: different kit lenses = no match; gen tag is wildcard when one side untagged (P1.J)
    if a_kit_lens and b_kit_lens:
        def _split_kit(k):
            m=re.match(r'(.+?)(?:_gen(\d))?$',k)
            return (m.group(1),m.group(2)) if m else (k,None)
        fa,ga=_split_kit(a_kit_lens); fb,gb=_split_kit(b_kit_lens)
        if fa!=fb: return 0                      # different focal range
        if ga and gb and ga!=gb: return 0        # both tagged, conflicting gen
        # 28-70 II kit (Bassam, Dec 18 2026): a body sold with both kit lenses (a7 IV) only matches an offer that
        # names the II lens; an untagged "with 28-70mm" kit is the older lens. The a7 V only ships with the II.
        if fa=='28-70mm' and (ga=='2')!=(gb=='2') and not re.search(r'\ba7\s*v\b|\ba7v\b|7m5|alpha 7 v\b',na+' '+nb): return 0

    # HARD RULE: bundle extras — canonicalized to concepts (BUG-T)
    _EC={'xlr_handle':['xlr handle unit','xlr handle','handle unit','xlr-h1','xlr h1','xlr kit'],
         'shooting_grip':['shooting grip','gp-vpt','vpt2bt','grip kit'],
         'wireless_remote':['wireless remote','remote commander'],
         'mic_kit':['microphone kit','ecm-w','wireless mic kit'],
         'creator_kit':['creator kit','vlogger kit','vlogging kit'],}
    def _extras(n):
        s=set()
        for c,al in _EC.items():
            if any(a in n for a in al): s.add(c)
        return s
    def _bundle(n):
        s=set()
        n=re.sub(r'(full[-\s]?frame\s*|super\s*)35\s*mm|35\s*mm\s*(full[-\s]?frame|sensor|format)',' ',n)  # sensor size, not a lens
        if re.search(r'\bbundle\b|باندل',n): s.add('bundle')
        if re.search(r'memory card|\bsd card|\bsdxc\b|\d+\s*gb\b',n): s.add('memory_card')
        # a second lens: "lenses", another lens brand, or two different focal lengths in one name
        if re.search(r'\blenses\b|\btwo lens|\bdual lens|\b2 lens',n) or _OTHER_BRAND_RE.search(n): s.add('second_lens')
        else:
            fl={re.sub(r'\s','',x) for x in re.findall(r'\d{2,3}(?:\s*-\s*\d{2,3})?\s*mm',n)}
            if len(fl)>=2: s.add('second_lens')
        return s
    ae,be=_extras(na)|_bundle(na),_extras(nb)|_bundle(nb)
    if ae!=be: return 0

    # HARD RULE: a1 vs a1 II — use gen tokens from extract_models (P1.M)
    # ma/mb already have 'a1gen1' or 'a1gen2' so compare directly
    if ('a1gen1' in ma and 'a1gen2' in mb) or ('a1gen2' in ma and 'a1gen1' in mb): return 0

    # HARD RULE: explicit color conflict → different products
    COLORS=['black','silver','white','blue','green','red']
    a_colors=[c for c in COLORS if c in na]
    b_colors=[c for c in COLORS if c in nb]
    if a_colors and b_colors and set(a_colors)!=set(b_colors): return 0

    # HARD RULE: kit vs bare (no body/kit info) → no match
    # A kit with a specific lens should never match a bare product name
    if a_has_kit and b_bare: return 0
    if b_has_kit and a_bare: return 0

    # Base score
    score=100
    # Bonus: exact same type (both same kit lens, or both body-only)
    if (a_has_kit and b_has_kit) or (a_body and b_body): score+=20
    # Color bonus
    for color in ['black','silver','white','blue','green']:
        if color in na and color in nb: score+=5; break

    # Lower score when one side is "bare" (no body/kit info) — so greedy assignment
    # always prefers specific-vs-specific matches over bare-vs-specific matches.
    # e.g. "a6400 with 16-50mm" vs "a6400 with 16-50mm" = 120 (wins first)
    # then "a6400 bare" vs "a6400 body only" = 90 (gets the remaining product)
    if a_bare and b_has_kit: score=min(score,85)
    if b_bare and a_has_kit: score=min(score,85)
    if a_bare and b_body: score=min(score,90)
    if b_bare and a_body: score=min(score,90)

    return score

def find_match(our,comps,pt):
    sc=scorer_for(pt)
    bs=0; bm=None
    for cp in comps:
        s=sc(our['name'],cp['name'])
        if s>bs: bs=s; bm=cp
    return bm if bs>=80 else None

# ── Build rows ────────────────────────────────────────────────────────────────
MIN_PRICE_RATIO=0.5
# Items where Bassam asked to keep the cheaper competitor offer even under half our price (Dec 18 2026).
NO_PRICE_FLOOR_SKUS={'SEL40F25G'}
_REFURB_RE=re.compile(r'\b(refurbished|refurb|renewed|pre-owned|preowned|open[\s-]?box|second[\s-]?hand)\b|\(used\)|\bused\s*-|مستعمل|مجدد')

_URL_JUNK_RE=re.compile(r'^(page|search|_search_\w+|_svs|utm_\w+|srsltid|ref|ref_|qid|sr|keywords)$',re.I)
def clean_url(u):
    """Drop search, paging and tracking parameters from a product link; the product page doesn't need them."""
    if not u or '?' not in u: return u
    base,_,q=u.partition('?'); q=q.split('#')[0]
    keep=[kv for kv in q.split('&') if kv and not _URL_JUNK_RE.match(kv.split('=')[0])]
    return base+('?'+'&'.join(keep) if keep else '')

def dedupe_our(our,pt):
    """AMT sometimes has two pages for one item (an old page and a new one). Keep one row per item:
    same SKU and same product by name. The kept page is the one in stock with a price, else the first."""
    sc=scorer_for(pt); kept=[]
    for o in our:
        sku=(o.get('sku') or '').upper()
        twin=next((k for k in kept if sku and (k.get('sku') or '').upper()==sku and sc(k['name'],o['name'])>=80),None)
        if not twin: kept.append(o); continue
        def rank(x): return (x.get('availability')=='In Stock', bool(x.get('price')))
        keep,drop=(o,twin) if rank(o)>rank(twin) else (twin,o)
        kept[kept.index(twin)]=keep
        log.info(f'[Our Site] duplicate page for {sku}: kept {keep["url"]} ({keep.get("price")}, {keep.get("availability")}), '
                 f'left out {drop["url"]} ({drop.get("price")}, {drop.get("availability")})')
    return kept

def build_rows(our,comp_data,pt):
    rows=[]; ts=datetime.now().strftime('%Y-%m-%d %H:%M')
    sc=scorer_for(pt)
    our=dedupe_our(our,pt)
    cleaned={}
    for src,lst in comp_data.items():
        seen=set(); out=[]
        for cp in lst or []:
            cu=clean_url(cp.get('url'))
            if cu in seen: continue
            seen.add(cu); out.append(dict(cp,url=cu))
        cleaned[src]=out
    comp_data=cleaned

    # Pre-compute greedy assignments: for each source, map our_url → best comp product
    assignments={src:{} for src in COMPETITORS}  # src → {our_url: comp_product}
    used_comp={src:set() for src in COMPETITORS}  # src → set of used comp URLs

    for src in COMPETITORS:
        comps=comp_data.get(src,[])
        if not comps: continue
        pairs=[]
        for o in our:
            for cp in comps:
                s=sc(o['name'],cp['name'])
                if s<80: continue
                if _REFURB_RE.search(norm(cp['name'])): continue   # renewed/refurbished/used is not the new item we sell
                # A real listing of the same Sony item never sells for under half our price:
                # that is a different item, a used/part listing or a misread (instalment) price.
                # Accessories match on the exact model code (ECM-W2BT, NP-FZ100...), so a cheap offer there is
                # a real offer and is kept; the floor guards the name-matched cameras and lenses only.
                if pt!='accessories' and (o.get('sku') or '').upper() not in NO_PRICE_FLOOR_SKUS and o.get('price') and cp.get('price') and cp['price']<MIN_PRICE_RATIO*o['price']:
                    log.info(f'[match] {src}: rejected {cp["name"][:50]} ({cp["price"]}) for {o["name"][:40]} ({o["price"]}): price too low')
                    continue
                pairs.append((s,o['url'],cp['url'],o,cp))
        pairs.sort(key=lambda x:-x[0])
        assigned_our=set(); assigned_comp=set()
        for s,our_url,comp_url,o,cp in pairs:
            if our_url in assigned_our or comp_url in assigned_comp: continue
            assignments[src][our_url]=cp
            assigned_our.add(our_url); assigned_comp.add(comp_url)
            used_comp[src].add(comp_url)

    # Build rows for our products
    for o in our:
        row={'timestamp':ts,'name':o['name'],'our_sku':o.get('sku',''),
             'our_price':o['price'],
             'our_availability':o['availability'],'our_url':o['url']}
        pfl=[(OUR_SITE,o['price'],o['url'])] if o['price'] and o['availability']=='In Stock' else []
        for src in COMPETITORS:
            m=assignments[src].get(o['url'])
            if m:
                diff=round(m['price']-o['price'],2) if m['price'] and o['price'] else None
                st=('Cheaper than competitor' if diff and diff>0 else
                    'More expensive' if diff and diff<0 else
                    'Same price' if diff==0 else 'Not listed')
                row[src]={'url':m['url'],'price':m['price'],'availability':m['availability'],'diff':diff,'status':st}
                if m['price'] and m['availability']=='In Stock': pfl.append((src,m['price'],m['url']))
            else:
                row[src]={'url':'','price':None,'availability':'','diff':None,'status':'Not listed'}
        if pfl:
            ch=min(pfl,key=lambda x:x[1])
            row['lowest_price']=ch[1]; row['cheapest_brand']=ch[0]; row['cheapest_link']=ch[2]
            row['our_diff_vs_cheapest']=round((o['price'] or 0)-ch[1],2)
        else:
            row['lowest_price']=row['cheapest_brand']=row['cheapest_link']=None
            row['our_diff_vs_cheapest']=None
        rows.append(row)

    # Consolidate unmatched competitor products:
    # Group all unmatched products across all sources by product similarity,
    # so the same product from multiple competitors appears in ONE row.
    unmatched=[]
    for src in COMPETITORS:
        for cp in comp_data.get(src,[]):
            if cp['url'] not in used_comp[src]:
                unmatched.append((src,cp))

    # Cluster unmatched products: same product = score >= 80 between them
    clusters=[]  # list of {src: cp}
    for src,cp in unmatched:
        placed=False
        for cluster in clusters:
            # Compare against any existing member of the cluster
            rep_src,rep_cp=next(iter(cluster.items()))
            if sc(cp['name'],rep_cp['name'])>=80:
                if src not in cluster:  # only one product per source per cluster
                    cluster[src]=cp
                    placed=True
                    break
        if not placed:
            clusters.append({src:cp})

    # Each cluster becomes one row
    for cluster in clusters:
        # Use the name from the first source in COMPETITORS order
        name=''; price=None
        for src in COMPETITORS:
            if src in cluster:
                name=cluster[src]['name']
                price=cluster[src]['price']
                break
        row={'timestamp':ts,'name':name,'our_sku':'','our_price':None,'our_availability':'Not listed','our_url':''}
        pfl=[]
        for src in COMPETITORS:
            if src in cluster:
                cp=cluster[src]
                row[src]={'url':cp['url'],'price':cp['price'],'availability':cp['availability'],'diff':None,'status':'Not listed'}
                if cp['price'] and cp['availability']=='In Stock': pfl.append((src,cp['price'],cp['url']))
            else:
                row[src]={'url':'','price':None,'availability':'','diff':None,'status':'Not listed'}
        if pfl:
            ch=min(pfl,key=lambda x:x[1])
            row['lowest_price']=ch[1]; row['cheapest_brand']=ch[0]; row['cheapest_link']=ch[2]
        else:
            row['lowest_price']=row['cheapest_brand']=row['cheapest_link']=None
        row['our_diff_vs_cheapest']=None
        rows.append(row)
    return rows

# ── Google Sheets ─────────────────────────────────────────────────────────────
GH=(['Timestamp','Product Name','SKU','Our Site (ksa.amt.tv)','',''] +
    sum([[s,'','','',''] for s in COMPETITORS],[]) + ['Summary','','',''])
CH=(['Timestamp','Product Name','SKU','Our Price (SAR)','Our Availability','Our Product URL'] +
    ['Product URL','Price (SAR)','Availability','Price Diff (SAR)','Status']*len(COMPETITORS) +
    ['Lowest Price (SAR)','Cheapest Brand','Cheapest Link','Our Price Diff vs Cheapest'])
SH=['Source','Total Products','Cheaper Than Us','More Expensive','Same Price','Not Listed','Updated']
SC={'Cheaper than competitor':{'red':0.20,'green':0.73,'blue':0.40},
    'More expensive':{'red':0.91,'green':0.27,'blue':0.27},
    'Same price':{'red':1.0,'green':0.90,'blue':0.20},
    'Not listed':{'red':0.85,'green':0.85,'blue':0.85}}

def get_client():
    if DRY_RUN: raise RuntimeError('get_client called during DRY_RUN')
    info=json.loads(SA_JSON)
    scopes=['https://www.googleapis.com/auth/spreadsheets','https://www.googleapis.com/auth/drive']
    return gspread.authorize(Credentials.from_service_account_info(info,scopes=scopes))

def make_url(url):
    """Wrap URL in HYPERLINK formula for Google Sheets."""
    if url and url.startswith('http'):
        # Escape double quotes in URL
        safe = url.replace('"', '%22')
        return f'=HYPERLINK("{safe}","{safe}")'
    return url or ''

def row2list(row):
    out=[row['timestamp'],row['name'],row.get('our_sku',''),
         row.get('our_price',''),row.get('our_availability',''),make_url(row.get('our_url',''))]
    for s in COMPETITORS:
        d=row.get(s,{})
        out+=[make_url(d.get('url','')),d.get('price',''),d.get('availability',''),d.get('diff',''),d.get('status','')]
    out+=[row.get('lowest_price',''),row.get('cheapest_brand',''),
          make_url(row.get('cheapest_link','')),row.get('our_diff_vs_cheapest','')]
    return out

def make_summary(rows,ts):
    out=[]
    for src in SOURCES:
        if src==OUR_SITE:
            t=sum(1 for r in rows if r.get('our_price')); c=me=sa=nl=0
        else:
            t=sum(1 for r in rows if r.get(src,{}).get('price'))
            c=sum(1 for r in rows if r.get(src,{}).get('status')=='Cheaper than competitor')
            me=sum(1 for r in rows if r.get(src,{}).get('status')=='More expensive')
            sa=sum(1 for r in rows if r.get(src,{}).get('status')=='Same price')
            nl=sum(1 for r in rows if r.get(src,{}).get('status')=='Not listed')
        out.append([src,t,c,me,sa,nl,ts])
    return out

def color_cells(ws,rows,sh):
    reqs=[]
    for ri,row in enumerate(rows):
        sr=ri+2
        for ci,src in enumerate(COMPETITORS):
            st=row.get(src,{}).get('status',''); col=SC.get(st)
            if not col: continue
            colidx=6+ci*5+4
            reqs.append({'repeatCell':{'range':{'sheetId':ws.id,'startRowIndex':sr,'endRowIndex':sr+1,
                'startColumnIndex':colidx,'endColumnIndex':colidx+1},
                'cell':{'userEnteredFormat':{'backgroundColor':col}},
                'fields':'userEnteredFormat.backgroundColor'}})
    for i in range(0,len(reqs),1000): sh.batch_update({'requests':reqs[i:i+1000]})

TAB_NAMES={'lenses':('Lenses','Lenses Summary'),'cameras':('Cameras','Cameras Summary'),
           'accessories':('Accessories','Accessories Summary')}

def write_sheet(client,pt,rows):
    if DRY_RUN: raise RuntimeError('write_sheet called during DRY_RUN')
    tn,sn=TAB_NAMES[pt]
    ts=datetime.now().strftime('%Y-%m-%d %H:%M')
    sh=client.open_by_key(GSHEET_ID)
    try: ws=sh.worksheet(tn)
    except gspread.WorksheetNotFound: ws=sh.add_worksheet(title=tn,rows=500,cols=70)
    sh.batch_update({'requests':[{'updateSheetProperties':{'properties':{'sheetId':ws.id,
        'gridProperties':{'columnCount':70}},'fields':'gridProperties.columnCount'}}]})
    ws.clear()
    data=[GH,CH]+[row2list(r) for r in rows]
    ws.update(values=data,range_name='A1',value_input_option='USER_ENTERED')
    color_cells(ws,rows,sh)
    log.info(f'Written {len(rows)} rows to [{tn}]')
    try: ws2=sh.worksheet(sn)
    except gspread.WorksheetNotFound: ws2=sh.add_worksheet(title=sn,rows=20,cols=10)
    ws2.clear()
    ws2.update(values=[SH]+make_summary(rows,ts),range_name='A1',value_input_option='RAW')
    log.info(f'Written summary to [{sn}]')

# ── Main ──────────────────────────────────────────────────────────────────────
COMP_KEYS={
    'Qomra':'qomra','Me Stores':'mestores','Abdulwahed':'abdulwahed',
    'Amazon SA':'amazon','Noon':'noon','CameraMix':'cameramix',
    'PClub':'pclub','CamTime':'camtime','AlamCam':'alamcam','CameraBox':'camerabox',
}
PARSERS={
    'our_site':parse_our_site,'qomra':parse_qomra,'mestores':parse_mestores,
    'abdulwahed':parse_abdulwahed,'amazon':parse_amazon,'noon':parse_noon,
    'cameramix':parse_cameramix,'pclub':parse_pclub,'camtime':parse_camtime,
    'alamcam':parse_alamcam,'camerabox':parse_camerabox,
}

def safe(key,label,pt):
    if pt=='accessories' and key!='our_site':
        return safe_accessories(key,label)
    try: return PARSERS[key](pt)
    except Exception as e: log.error(f'[{label}] FAILED: {e}'); return []

ACC_PAGES_PER_SEARCH=3   # fetches allowed per search page (covers retries / page 2)
def safe_accessories(key,label):
    """Run a site parser once per accessory search URL, merging the results."""
    cfg=URLS['accessories'].get(key)
    urls=cfg if isinstance(cfg,list) else [cfg]
    out=[]; seen=set()
    for u in urls:
        if u is not None: URLS['accessories'][key]=u
        _FETCH_BUDGET[0]=ACC_PAGES_PER_SEARCH
        try: res=PARSERS[key]('accessories')
        except Exception as e: log.error(f'[{label}] accessories FAILED ({u}): {e}'); res=[]
        finally: _FETCH_BUDGET[0]=None
        for p in res:
            if p['url'] not in seen: seen.add(p['url']); out.append(p)
        if key=='abdulwahed': break   # Algolia: one call covers all ACC_QUERIES
    URLS['accessories'][key]=cfg
    log.info(f'[{label}] accessories: {len(out)}'); return out

def dry_run_dump(name,data):
    os.makedirs('dry_run',exist_ok=True)
    with open(os.path.join('dry_run',name),'w',encoding='utf-8') as f:
        json.dump(data,f,ensure_ascii=False,indent=1,default=str)
    log.info(f'[DRY_RUN] wrote dry_run/{name}')
    # Artifacts can't always be downloaded, so also print the data in the log (gzip+base64).
    import gzip,base64
    blob=base64.b64encode(gzip.compress(json.dumps(data,ensure_ascii=False,default=str).encode('utf-8'))).decode()
    print(f'DRYRUN_B64_BEGIN {name}',flush=True)
    for i in range(0,len(blob),4000): print(blob[i:i+4000],flush=True)
    print(f'DRYRUN_B64_END {name}',flush=True)

def main():
    import time as _time
    START_TIME = _time.time()
    MAX_SECONDS = 18000  # 5 hours max total scraping time

    def elapsed(): return _time.time() - START_TIME
    def time_ok(): return elapsed() < MAX_SECONDS

    log.info('=== Sony Price Comparison Scraper Started ===')
    if DRY_RUN: log.warning(f'=== DRY RUN: the Google Sheet will NOT be touched (scope={DRY_RUN_SCOPE or "full"}) ===')
    client=None if DRY_RUN else get_client()
    amit_report=[]
    types=['lenses','cameras','accessories']
    if DRY_RUN and DRY_RUN_SCOPE in ('lenses','cameras','accessories'): types=[DRY_RUN_SCOPE]
    for pt in types:
        log.info(f'\n─── Scraping {pt.upper()} ───')
        if DRY_RUN and DRY_RUN_SCOPE=='amit_only':
            if pt=='accessories':
                acc=parse_our_accessories()
                found={a['sku'] for a in acc}
                for a in AMIT_ACCESSORIES:
                    hit=next((x for x in acc if x['sku']==a['sku']),None)
                    amit_report.append({'sku':a['sku'],'tab':pt,
                        'status':'found' if hit else 'not found on AMT site',
                        'name':hit['name'] if hit else '','url':hit['url'] if hit else '',
                        'price':hit['price'] if hit else None,'availability':hit['availability'] if hit else ''})
            else:
                added,rep=find_amit_extras(pt,[])
                amit_report+=rep
            continue
        if pt=='accessories':
            try: our=parse_our_accessories()
            except Exception as e: log.error(f'[Our Site] accessories FAILED: {e}'); our=[]
        else:
            our=safe('our_site','Our Site',pt)
            try:
                added,rep=find_amit_extras(pt,our)
                our+=added; amit_report+=rep
            except Exception as e: log.error(f'[Amit extras] FAILED: {e}')
        cd={}
        for label,key in COMP_KEYS.items():
            if not time_ok():
                log.warning(f'Time limit reached, skipping {label}')
                cd[label]=[]
                continue
            cd[label]=safe(key,label,pt)
        rows=build_rows(our,cd,pt)
        if DRY_RUN:
            dry_run_dump(f'{pt}_inputs.json',{'our':our,'competitors':cd})
            dry_run_dump(f'{pt}_rows.json',rows)
            # the exact values the sheet tab would get (header rows + data), URLs left plain
            dry_run_dump(f'{pt}_sheet_values.json',[GH,CH]+[[c[12:].split('","')[0] if isinstance(c,str) and c.startswith('=HYPERLINK("') else c for c in row2list(r)] for r in rows])
        else: write_sheet(client,pt,rows)
        log.info(f'[{pt}] Done — {len(rows)} rows | elapsed {elapsed():.0f}s')
    log.info('=== Amit price-match lookup ===')
    for r in amit_report:
        log.info(f"[Amit extras] {r['sku']} ({r['tab']}): {r['status']} | {r.get('name','')} | {r.get('url','')}")
    if DRY_RUN: dry_run_dump('amit_extras_report.json',amit_report)
    log.info('=== Scraper Finished ===')

if __name__=='__main__':
    main()
