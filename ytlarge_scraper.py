import re
from curl_cffi import requests

class MonetizationChecker:
    @staticmethod
    def extract_monetization_data(rsc_text: str) -> dict:
        """
        Extracts monetization data using regex patterns from the RSC string payload.
        """
        data = {}
        
        def safe_extract(pattern, text, is_float=False, is_bool=False, default=None):
            match = re.search(pattern, text)
            if not match: return default
            val = match.group(1)
            if is_bool: return val.lower() == 'true'
            if is_float: return float(val)
            # Try int if looks integer
            if val.isdigit(): return int(val)
            return val

        data['isMonetized'] = safe_extract(r'"isMonetized":(true|false)', rsc_text, is_bool=True)
        data['authenticityScore'] = safe_extract(r'"score":(\d+)', rsc_text, is_float=True)
        
        data['subscribers'] = safe_extract(r'"subscribers":(\d+)', rsc_text, is_float=True)
        data['totalViews'] = safe_extract(r'"totalViews":(\d+)', rsc_text, is_float=True)
        data['videoCount'] = safe_extract(r'"videoCount":(\d+)', rsc_text, is_float=True)
        
        data['totalRevenue'] = safe_extract(r'"totalRevenue":([\d\.]+)', rsc_text, is_float=True)
        
        data['uploadFreqMonth'] = safe_extract(r'"uploadFrequency":\{.*?"perMonth":([\d\.]+)', rsc_text, is_float=True)
        data['uploadFreqWeek'] = safe_extract(r'"uploadFrequency":\{.*?"perWeek":([\d\.]+)', rsc_text, is_float=True)
        
        data['viewsPerDay'] = safe_extract(r'"viewsAnalytics":\{.*?"perDay":([\d\.]+)', rsc_text, is_float=True)
        data['viewsPerMonth'] = safe_extract(r'"viewsAnalytics":\{.*?"perMonth":([\d\.]+)', rsc_text, is_float=True)
        data['viewsPerVideo'] = safe_extract(r'"viewsAnalytics":\{.*?"perVideo":([\d\.]+)', rsc_text, is_float=True)
        
        data['category'] = safe_extract(r'"category":\{"main":"([^"]+)"', rsc_text)
        
        # Additional Metadata
        import html
        
        match_details = re.search(r'youtube\.com/channel/[^"]+","title":"((?:\\.|[^"\\])*?)","description":"((?:\\.|[^"\\])*?)"', rsc_text)
        if match_details:
            # Decode json escaped characters
            data['title'] = match_details.group(1).encode('utf-8').decode('unicode_escape')
            data['description'] = match_details.group(2).encode('utf-8').decode('unicode_escape')
        else:
            data['title'] = "N/A"
            data['description'] = "N/A"
            
        match_avatar = re.search(r'"avatarImages":\{"default":"([^"]+)"', rsc_text)
        data['avatar'] = match_avatar.group(1) if match_avatar else None
        
        match_banner = re.search(r'"bannerImages":\{"default":"([^"]+)"', rsc_text)
        data['banner'] = match_banner.group(1) if match_banner else None
        
        match_join = re.search(r'"joinDate":\{"date":"([^"T]+)', rsc_text)
        data['joinDate'] = match_join.group(1) if match_join else None
        data['country'] = safe_extract(r'"location":\{"country":"([^"]+)"', rsc_text)
        
        # UI specific values injected in array format
        data['annualRevenue'] = safe_extract(r'"Estimated Annual Revenue","value":([\d\.]+)', rsc_text, is_float=True)
        data['monthlyRevenue'] = safe_extract(r'"Estimated Monthly Earnings","value":([\d\.]+)', rsc_text, is_float=True)
        
        match_pot = re.search(r'"Potential Revenue Range \([^)]+\)","value":\[([\d\.]+),([\d\.]+)\]', rsc_text)
        if match_pot:
            data['potRevMin'] = float(match_pot.group(1))
            data['potRevMax'] = float(match_pot.group(2))
            
        data['regionRestriction'] = safe_extract(r'"hasRegionRestriction":(true|false)', rsc_text, is_bool=True)
        data['ageRestriction'] = safe_extract(r'"isAgeRestricted":(true|false)', rsc_text, is_bool=True)
        data['madeForKids'] = safe_extract(r'"madeForKids":(true|false)', rsc_text, is_bool=True)
        data['language'] = safe_extract(r'"language":"([^"]+)"', rsc_text)
        data['website'] = safe_extract(r'"website":"([^"]+)"', rsc_text)
        data['uploadFreqYear'] = safe_extract(r'"uploadFrequency":\{.*?"perYear":([\d\.]+)', rsc_text, is_float=True)
        data['viewsPerYear'] = safe_extract(r'"viewsAnalytics":\{.*?"perYear":([\d\.]+)', rsc_text, is_float=True)

        # Exract tags list
        match_tags = re.search(r'"tags":\[(.*?)\]', rsc_text)
        if match_tags:
            data['tags'] = [t.strip('"') for t in match_tags.group(1).split(',')]
        else:
            data['tags'] = []
            
        return data

    @staticmethod
    def get_channel_info(channel_id: str) -> dict:
        """
        Fetches the monetization and revenue stats for a given YouTube Channel ID or handle.

        Fast path  (UC... IDs): single RSC request with proper Next.js headers.
        Slow path  (@handle / /c/ / custom names): HTML pre-fetch to resolve the redirect,
                   then RSC request.
        """
        BASE = "https://ytlarge.com"
        RSC_KEY = "mrpda"

        def _rsc_headers(path: str) -> dict:
            return {
                "accept": "*/*",
                "accept-language": "en-US,en;q=0.9",
                "rsc": "1",
                "next-router-state-tree": (
                    "%5B%22%22%2C%7B%22children%22%3A%5B%22__PAGE__%22"
                    "%2C%7B%7D%5D%7D%2Cnull%2Cnull%2Ctrue%5D"
                ),
                "next-url": path,
                "origin": BASE,
                "referer": f"{BASE}{path}",
                "sec-fetch-dest": "empty",
                "sec-fetch-mode": "cors",
                "sec-fetch-site": "same-origin",
            }

        def _fetch_rsc(path: str, cookies=None) -> str:
            r = requests.get(
                f"{BASE}{path}?_rsc={RSC_KEY}",
                headers=_rsc_headers(path),
                impersonate="chrome120",
                timeout=20,
                cookies=cookies or {},
            )
            r.raise_for_status()
            return r.text

        try:
            path = f"/monetization-checker/channel/{channel_id}"
            cookies = None

            # @handle / custom names need a redirect resolution step
            needs_redirect = not channel_id.startswith("UC")
            if needs_redirect:
                r0 = requests.get(
                    f"{BASE}{path}",
                    headers={
                        "accept": "text/html,application/xhtml+xml,*/*;q=0.8",
                        "accept-language": "en-US,en;q=0.9",
                        "sec-fetch-dest": "document",
                        "sec-fetch-mode": "navigate",
                        "sec-fetch-site": "none",
                    },
                    impersonate="chrome120",
                    timeout=20,
                    allow_redirects=True,
                )
                r0.raise_for_status()
                cookies = r0.cookies

                redirect_match = re.search(
                    r'NEXT_REDIRECT[^"]*?/monetization-checker/channel/([^;/"\\]+)',
                    r0.text,
                )
                if redirect_match:
                    resolved_id = re.sub(r'^[a-z]{2}/', '', redirect_match.group(1))
                    path = f"/monetization-checker/channel/{resolved_id}"

            text = _fetch_rsc(path, cookies)

            if 'Channel ID is invalid' in text and '"isMonetized"' not in text:
                return {"error": "Kênh không tồn tại hoặc ID không hợp lệ. Vui lòng kiểm tra lại."}

            data = MonetizationChecker.extract_monetization_data(text)

            if data.get('isMonetized') is None and data.get('subscribers') is None:
                return {"error": "Không thể bóc tách dữ liệu (ytlarge.com có thể đang bị chặn tạm thời)."}

            return data

        except Exception as e:
            return {"error": f"Lỗi kết nối: {str(e)}"}




