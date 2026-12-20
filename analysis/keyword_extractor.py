"""
analysis/keyword_extractor.py
Basic keyword extraction and counting for channel video titles.
"""

import re
from collections import defaultdict
from typing import List, Dict

STOP_WORDS = {
    # Vietnamese
    "và", "của", "là", "có", "được", "cho", "với", "không", "các", "những", 
    "một", "trong", "đã", "người", "sẽ", "để", "làm", "từ", "này", "khi",
    "đến", "nào", "đó", "cách", "gì", "tại", "về", "ra", "như", "nhiều",
    "mới", "hơn", "nhưng", "rất", "thể", "sau", "chỉ", "cần", "cùng", "hay",
    "hay", "cực", "lại", "ngày", "đi", "tháng", "năm", "bị", "bởi", "thì",
    "đang", "nên", "vẫn", "đều", "nếu", "bạn", "mình", "tôi", "anh", "chị",
    "em", "họ", "chúng", "ông", "bà", "clip", "video", "phần", "tập", "full",
    "vlog", "shorts", "short", "youtube", "review",
    # English
    "the", "be", "to", "of", "and", "a", "in", "that", "have", "i", "it", 
    "for", "not", "on", "with", "he", "as", "you", "do", "at", "this", 
    "but", "his", "by", "from", "they", "we", "say", "her", "she", "or", 
    "an", "will", "my", "one", "all", "would", "there", "their", "what", 
    "so", "up", "out", "if", "about", "who", "get", "which", "go", "me",
    "vs", "is", "are", "was", "were", "am", "can", "could", "should", "how",
    "why", "when", "where", "our", "your", "its", "too", "very", "much", "many"
}

def clean_text(text: str) -> str:
    text = re.sub(r'[^\w\s\u0102-\u1EF9]', ' ', text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text.lower()

def extract_ngrams(words: List[str], n: int) -> List[str]:
    ngrams = []
    for i in range(len(words) - n + 1):
        ngrams.append(" ".join(words[i:i+n]))
    return ngrams

def analyze_keywords_fallback(videos: List[dict]) -> List[Dict]:
    """
    Fallback n-gram analysis if AI is not used.
    """
    keyword_stats = defaultdict(lambda: {"count": 0, "total_views": 0})
    
    for v in videos:
        title = v.get("title", "")
        if isinstance(title, dict): 
             title = title.get("title", "")
        
        views = int(v.get("view_count") or 0)
        
        clean = clean_text(title)
        words = [w for w in clean.split() if w and w not in STOP_WORDS]
        
        found_ngrams = set()
        for n in range(1, 4):
            ngrams = extract_ngrams(words, n)
            for ngram in ngrams:
                if len(ngram) < 2 or ngram.isnumeric():
                    continue
                found_ngrams.add(ngram)
                
        for ngram in found_ngrams:
            keyword_stats[ngram]["count"] += 1
            keyword_stats[ngram]["total_views"] += views
            
    results = []
    for kw, stats in keyword_stats.items():
        if stats["count"] <= 1:
            continue
            
        avg_views = int(stats["total_views"] / stats["count"])
        results.append({
            "keyword": kw,
            "count": stats["count"],
            "avg_views": avg_views
        })
        
    results.sort(key=lambda x: (x["count"], x["avg_views"]), reverse=True)
    return results[:100]

def analyze_keywords_ai(videos: List[dict], ai_keywords: List[dict]) -> List[Dict]:
    """
    Search exact occurrences of AI-generated keywords in video titles and mix stats into the dictionaries.
    """
    keyword_stats = defaultdict(lambda: {"count": 0, "total_views": 0})
    
    kw_mapping = {}
    for kw_dict in ai_keywords:
        kw = kw_dict.get("keyword", "").strip()
        if kw:
            kw_mapping[kw.lower()] = kw_dict
    
    for v in videos:
        title = v.get("title", "")
        if isinstance(title, dict): 
             title = title.get("title", "")
        
        views = int(v.get("view_count") or 0)
        title_lower = title.lower()
        
        for k_lower, kw_dict in kw_mapping.items():
            if k_lower in title_lower:
                k_original = kw_dict["keyword"].strip()
                keyword_stats[k_original]["count"] += 1
                keyword_stats[k_original]["total_views"] += views
                
    results = []
    # Merge existing AI data with count stats
    for kw_dict in ai_keywords:
        k_original = kw_dict.get("keyword", "").strip()
        if not k_original:
            continue
            
        stats = keyword_stats.get(k_original, {"count": 0, "total_views": 0})
        count = stats["count"]
        # Allow even 0 counts to show up so we see AI's idea
        avg_views = int(stats["total_views"] / count) if count > 0 else 0
        
        # Merge all data into one flat dictionary
        res_dict = {
            "keyword": k_original,
            "count": count,
            "avg_views": avg_views,
            "type": kw_dict.get("type", "Niche"),
            "potential": kw_dict.get("potential", "")
        }
        results.append(res_dict)
        
    results.sort(key=lambda x: (x["count"], x["avg_views"]), reverse=True)
    return results
