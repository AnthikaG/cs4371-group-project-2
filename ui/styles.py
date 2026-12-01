import streamlit as st


def inject_css() -> None:
    st.markdown(
        """
        <style>
        html, body, [class*="stApp"], [class*="st-"], button, input,
        textarea, select {
            font-family: "Times New Roman", Times, serif !important;
            font-size: 17px;
        }

        *, *::before, *::after {
            font-family: "Times New Roman", Times, serif !important;
        }

        [data-testid="stIconMaterial"] {
            font-family: "Material Symbols Rounded" !important;
            font-weight: normal !important;
            font-style: normal !important;
            line-height: 1 !important;
            letter-spacing: normal !important;
            text-transform: none !important;
            white-space: nowrap !important;
            direction: ltr !important;
            font-feature-settings: "liga";
            -webkit-font-feature-settings: "liga";
        }

        [data-testid="stAppViewBlockContainer"],
        .main .block-container {
            max-width: 1100px;
            padding: 1.75rem 2rem 3rem;
        }

        [data-testid="stAppViewContainer"] {
            background:
                radial-gradient(circle at 4% 2%, rgba(20, 184, 166, 0.08), transparent 28%),
                linear-gradient(135deg, #F7FBFA 0%, #F1F8F6 55%, #F8FBFA 100%);
        }

        [data-testid="stSidebar"] > div:first-child {
            background: linear-gradient(180deg, #EAF5F2 0%, #F4F9F8 100%);
            border-right: 1px solid #DCEBE7;
        }

        .safestay-hero {
            margin-bottom: 1.25rem;
            padding: 1.4rem 1.75rem;
            color: #0F172A;
            background: linear-gradient(125deg, #E0F2EE, #F0F8F6 68%, #E9F6F3);
            border: 1px solid #D4E9E3;
            border-radius: 22px;
            box-shadow: 0 8px 24px rgba(15, 23, 42, 0.055);
        }

        .safestay-hero h1 {
            margin: 0;
            color: #0F766E;
            font-size: 2.05rem;
            line-height: 1.15;
        }

        .safestay-hero p {
            margin: 0.5rem 0 0;
            color: #475569;
            font-size: 1rem;
        }

        [data-testid="stChatMessage"],
        [data-testid="stExpander"],
        [data-testid="stForm"],
        [data-testid="stMetric"] {
            border: 1px solid #E1ECE9;
            border-radius: 20px;
            background: rgba(255, 255, 255, 0.94);
            box-shadow: 0 8px 24px rgba(15, 23, 42, 0.055);
        }

        [data-testid="stChatMessage"] {
            padding: 1rem 1.15rem;
            margin-bottom: 0.9rem;
        }

        [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {
            margin-left: 8%;
            background: #EDF7F5;
            border-color: #D8EAE5;
        }

        [data-testid="stChatMessageAvatarAssistant"] {
            display: grid;
            width: 2.7rem;
            height: 2.7rem;
            place-items: center;
            color: #FFFFFF;
            background: #0F766E;
            border-radius: 50%;
        }

        [data-testid="stChatMessageAvatarAssistant"] [data-testid="stIconMaterial"] {
            color: #FFFFFF;
        }

        [data-testid="stMetric"] {
            padding: 1rem 1.15rem;
        }

        .price-badge {
            display: inline-flex;
            margin: 0.25rem 0 1rem;
            padding: 0.45rem 0.8rem;
            color: #0F766E;
            background: #E8F5F2;
            border: 1px solid #D2E8E2;
            border-radius: 999px;
            font-weight: 600;
        }

        .incident-note {
            margin: 0.6rem 0 1rem;
            padding: 0.8rem 1rem;
            color: #334155;
            background: #F4F9F8;
            border: 1px solid #DCEBE7;
            border-radius: 16px;
            font-size: 0.95rem;
        }

        .map-legend {
            display: flex;
            gap: 1.25rem;
            align-items: center;
            margin: 0.5rem 0 1.5rem;
        }

        .map-legend-dot {
            display: inline-block;
            width: 0.7rem;
            height: 0.7rem;
            margin-right: 0.4rem;
            border-radius: 50%;
            vertical-align: middle;
        }

        .map-legend-dot.hotel {
            background: #0F766E;
        }

        .map-legend-dot.attraction {
            background: #F97316;
        }

        .stTabs [data-baseweb="tab-list"] {
            gap: 0.6rem;
            border-bottom: 0;
        }

        .stTabs [data-baseweb="tab"] {
            height: auto;
            padding: 0.55rem 1.15rem;
            color: #0F172A;
            background: rgba(255, 255, 255, 0.8);
            border: 1px solid #DCEBE7;
            border-radius: 999px;
        }

        .stTabs [data-baseweb="tab"][aria-selected="true"] {
            color: #FFFFFF;
            background: #0F766E;
            border-color: #0F766E;
        }

        .stTabs [data-baseweb="tab-highlight"],
        .stTabs [data-baseweb="tab-border"] {
            display: none;
        }

        [data-testid="stSidebar"] [data-testid="stButton"] > button {
            width: 100%;
            border-radius: 14px;
            border-color: #CFE3DE;
            background: rgba(255, 255, 255, 0.8);
        }

        [data-testid="stChatInput"] [data-baseweb="textarea"] {
            background: #FFFFFF !important;
            border: 1px solid #D6E7E2 !important;
            border-radius: 22px !important;
            box-shadow: 0 8px 24px rgba(15, 23, 42, 0.07);
        }

        [data-testid="stChatInput"] button {
            color: #FFFFFF !important;
            background: #0F766E !important;
            border-radius: 50% !important;
        }

        [data-testid="stChatInput"] button:disabled {
            color: #64748B !important;
            background: #E7F0EE !important;
        }

        #MainMenu,
        footer {
            visibility: hidden;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
