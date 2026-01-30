# -*- coding: utf-8 -*-
import os
import streamlit as st
import yfinance as yf
import plotly.graph_objects as go
import requests
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from urllib.parse import quote_plus

# ========== 설정 구역 ==========
# Streamlit Cloud: st.secrets["GEMINI_API_KEY"] 사용. 로컬: 환경변수 GEMINI_API_KEY 또는 미설정 시 경고
def _get_gemini_api_key():
    try:
        key = (st.secrets.get("GEMINI_API_KEY") or os.environ.get("GEMINI_API_KEY") or "").strip()
        if key:
            return key
    except (FileNotFoundError, AttributeError, KeyError):
        pass
    return (os.environ.get("GEMINI_API_KEY") or "").strip()

# 기본 고정 종목 리스트
DEFAULT_TICKERS = [
    ("한화시스템 (272210.KS)", "272210.KS"),
]

def _label_to_company_and_ticker(label, label_to_ticker):
    """selected_labels 항목에서 회사명과 티커를 추출. (company_name, ticker) 튜플 반환."""
    ticker = label_to_ticker.get(label) or label
    if " (" in label and label.endswith(")"):
        company_name = label.rsplit(" (", 1)[0].strip()
    else:
        company_name = label
    return company_name, ticker


# 구글 뉴스 RSS URL (한국어, 회사명+주식 검색)
GOOGLE_NEWS_RSS_URL = "https://news.google.com/rss/search?q={query}&hl=ko&gl=KR&ceid=KR:ko"

# 분석에 사용할 최대 기간(일). 리소스 최소화를 위해 1년으로 제한
MAX_PERIOD_DAYS = 365


@st.cache_data(ttl=1800)
def fetch_news(company_name):
    """
    구글 뉴스 RSS로 뉴스 수집. yfinance 대신 사용.
    URL: https://news.google.com/rss/search?q={company_name}+주식&hl=ko&gl=KR&ceid=KR:ko
    requests + xml.etree.ElementTree 로 title, link 최소 10개 이상 추출.
    """
    query = (company_name or "").strip()
    if not query:
        return [], "회사명이 비어 있습니다."

    try:
        # 쿼리 인코딩 (한글 등)
        search_term = f"{query} 주식"
        url = GOOGLE_NEWS_RSS_URL.format(query=quote_plus(search_term))
        resp = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"})
        resp.raise_for_status()
    except requests.exceptions.RequestException as e:
        return [], f"RSS 요청 실패: {str(e)}"
    except Exception as e:
        return [], f"뉴스 수집 오류: {str(e)}"

    try:
        root = ET.fromstring(resp.content)
        # RSS 2.0: <rss><channel><item>...</item></channel></rss>
        # 네임스페이스 있을 수 있음
        channel = root.find("channel")
        if channel is None:
            channel = root.find("{http://purl.org/rss/1.0/}channel") or root.find(".//channel")
        if channel is None:
            return [], "RSS 형식 오류: channel 없음"

        items = []
        for item in list(channel.findall("item"))[:20]:
            try:
                title_el = item.find("title")
                link_el = item.find("link")
                title = (title_el.text or "").strip() if title_el is not None else ""
                link = (link_el.text or "").strip() if link_el is not None else ""
                if not title and title_el is not None and title_el.text is None and len(title_el) > 0:
                    title = (title_el.itertext() and "".join(title_el.itertext()) or "").strip()
                if title:
                    items.append({"title": title, "link": link, "publisher": ""})
            except Exception:
                continue

        if not items:
            return [], "수집된 뉴스가 없습니다."
        return items[:15], None
    except ET.ParseError as e:
        return [], f"RSS 파싱 오류: {str(e)}"
    except Exception as e:
        return [], f"뉴스 파싱 오류: {str(e)}"


def generate_gemini_report(ticker, company_name, news_items):
    """
    티커와 회사명을 명시적으로 받아, 해당 회사에 대해서만 분석하도록 프롬프트에 반영합니다.
    API 키는 st.secrets 또는 환경변수에서 가져옵니다.
    """
    if not news_items:
        return None, "수집된 뉴스가 없습니다."

    api_key = _get_gemini_api_key()
    if not api_key:
        return None, "❌ GEMINI_API_KEY가 설정되지 않았습니다. Streamlit Cloud에서는 Settings → Secrets에 추가하세요."

    list_url = f"https://generativelanguage.googleapis.com/v1/models?key={api_key}"
    
    try:
        list_res = requests.get(list_url)
        models_data = list_res.json()
        
        available_models = [
            m['name'] for m in models_data.get('models', []) 
            if 'generateContent' in m.get('supportedGenerationMethods', [])
        ]
        
        if not available_models:
            return None, "❌ 사용 가능한 모델이 없습니다. API 키 설정을 확인해주세요."

        target_model = "models/gemini-1.5-flash" if "models/gemini-1.5-flash" in available_models else available_models[0]
        analyze_url = f"https://generativelanguage.googleapis.com/v1/{target_model}:generateContent?key={api_key}"
        
        processed_news = [f"- {n.get('title') or '제목 없음'}" for n in news_items[:10]]
        news_text = "\n".join(processed_news)
        
        # 키워드 검색 시 타사 뉴스가 섞일 수 있으므로, 관련 뉴스 위주·노이즈 무시 지시
        prompt = f"""당신은 전문 주식 분석가입니다.

**중요**: 티커 {ticker}의 회사명은 {company_name}입니다. 반드시 이 회사에 대해서만 분석하세요.
제공된 뉴스 중 {company_name}과 관련이 깊은 뉴스 위주로 분석하고, 노이즈(관련 없는 뉴스)는 무시하세요. 관련 뉴스가 없으면 그에 맞게 짧게 서술하세요.

위 뉴스를 바탕으로 한글 분석 보고서를 작성해 주세요.

[뉴스 목록]
{news_text}"""

        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.3}
        }

        response = requests.post(analyze_url, json=payload, timeout=60) 
        res_json = response.json()

        if response.status_code == 200:
            return res_json['candidates'][0]['content']['parts'][0]['text'], None
        else:
            return None, f"❌ 분석 실패: {res_json.get('error', {}).get('message', '알 수 없는 오류')}"

    except requests.exceptions.Timeout:
        return None, "❌ 분석 시간이 너무 오래 걸립니다. 다시 시도해 주세요."
    except Exception as e:
        return None, f"❌ 에러 발생: {str(e)}"

# --- 나머지 유틸리티 함수 (기존과 동일) ---

def _quote_attr(q, attr: str, default=None):
    if hasattr(q, "get"): return q.get(attr, default)
    return getattr(q, attr, default)

@st.cache_data(ttl=1800)
def search_tickers(query: str):
    query = (query or "").strip()
    if not query: return [], "검색어를 입력해 주세요."
    try:
        search = yf.Search(query, max_results=10)
        quotes = search.quotes or []
        result = []
        seen = set()
        for q in quotes:
            symbol = _quote_attr(q, "symbol")
            if not symbol or symbol in seen: continue
            seen.add(symbol)
            name = _quote_attr(q, "longName") or _quote_attr(q, "shortName") or symbol
            result.append((f"{name} ({symbol})", symbol))
        return result, None
    except Exception as e:
        return [], f"검색 오류: {str(e)}"

@st.cache_data(ttl=1800)
def fetch_stock_data(ticker: str, period_days: int):
    """주가 history와 info만 반환 (캐시 가능). 기간은 최대 MAX_PERIOD_DAYS(1년)로 제한."""
    try:
        period_days = min(int(period_days), MAX_PERIOD_DAYS)
        stock = yf.Ticker(ticker)
        end_date = datetime.now()
        start_date = end_date - timedelta(days=period_days)
        hist = stock.history(start=start_date, end=end_date)
        if hist.empty:
            return None, "데이터가 없습니다."
        info = stock.info
        return (hist, info), None
    except Exception as e:
        return None, str(e)

def format_market_cap(value):
    if value is None: return "N/A"
    try:
        v = int(value)
        if v >= 1_000_000_000_000: return f"{v / 1_000_000_000_000:.2f}조"
        if v >= 1_000_000_000: return f"{v / 1_000_000_000:.1f}억"
        return f"{v:,}"
    except: return "N/A"

def run_app():
    st.set_page_config(page_title="기업정보 분석 플랫폼 젬이니", layout="wide")
    
    if "ticker_options" not in st.session_state:
        st.session_state["ticker_options"] = [t[0] for t in DEFAULT_TICKERS]
        st.session_state["label_to_ticker"] = {t[0]: t[1] for t in DEFAULT_TICKERS}

    st.title("기업정보 분석 플랫폼 젬이니")

    with st.sidebar:
        st.header("⚙️ 설정")
        if not _get_gemini_api_key():
            st.warning("GEMINI API 키가 설정되지 않았습니다. Cloud에서는 **Settings → Secrets**에 `GEMINI_API_KEY`를 추가하세요. 로컬에서는 환경변수로 설정할 수 있습니다.")
        search_query = st.text_input("종목 검색", placeholder="예: 한화시스템, 삼성전자")
        if st.button("검색"):
            opts, err = search_tickers(search_query)
            if not err:
                st.session_state["ticker_options"] = [o[0] for o in opts]
                st.session_state["label_to_ticker"] = {o[0]: o[1] for o in opts}
        
        selected_labels = st.multiselect("종목 선택", options=st.session_state["ticker_options"], default=[t[0] for t in DEFAULT_TICKERS])
        period_days = st.slider("분석 기간", 7, 365, 14)
        generate_clicked = st.button("📊 보고서 생성", type="primary")

    if generate_clicked and selected_labels:
        label_to_ticker = st.session_state["label_to_ticker"]
        company_ticker_pairs = [
            _label_to_company_and_ticker(l, label_to_ticker) for l in selected_labels
        ]
        tickers = [t for _, t in company_ticker_pairs]
        tabs = st.tabs([f"📌 {t}" for t in tickers])

        with st.spinner("데이터 수집 및 분석 중..."):
            for idx, (company_name, ticker) in enumerate(company_ticker_pairs):
                with tabs[idx]:
                    res, err = fetch_stock_data(ticker, period_days)
                    if err:
                        st.error(err)
                        continue
                    hist, info = res

                    fig = go.Figure(data=[go.Scatter(x=hist.index, y=hist['Close'], name="Close", line=dict(color="#1f77b4"))])
                    fig.update_layout(template="plotly_white", margin=dict(l=20, r=20, t=40, b=20))
                    st.plotly_chart(fig, use_container_width=True)

                    c1, c2, c3 = st.columns(3)
                    c1.metric("PER", f"{info.get('trailingPE', 0):.2f}" if info.get('trailingPE') else "N/A")
                    c2.metric("시가총액", format_market_cap(info.get('marketCap')))
                    c3.metric("52주 최고가", f"{info.get('fiftyTwoWeekHigh', 0):,}" if info.get('fiftyTwoWeekHigh') else "N/A")

                    st.subheader("📝 AI 분석 보고서")
                    try:
                        news_items, news_err = fetch_news(company_name)
                    except Exception as e:
                        news_items, news_err = [], str(e)
                    if news_err:
                        st.warning(f"뉴스 수집 중 오류: {news_err}")
                    if news_items:
                        st.sidebar.info(f"뉴스 수집 성공: {len(news_items)}건")
                    report, r_err = generate_gemini_report(ticker, company_name, news_items)
                    if r_err:
                        st.error(r_err)
                    else:
                        st.markdown(report)

if __name__ == "__main__":
    run_app()