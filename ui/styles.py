import streamlit as st


def inject_css() -> None:
    st.markdown(
        """
        <style>
        :root {
            --ss-ink: #321B45;
            --ss-muted: #674D73;
            --ss-berry: #87296F;
            --ss-coral: #D24F63;
            --ss-border: #E6CFE8;
            --ss-lavender: #F3E6F5;
            --ss-blush: #FBEAF2;
            --ss-paper: #FFFBFE;
            --ss-card-shadow: 0 8px 24px rgba(49, 23, 70, 0.07);
        }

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

        [data-testid="stSidebar"] {
            background: #A34491;
            border-right: 1px solid var(--ss-border);
        }

        [data-testid="stSidebar"] h3,
        [data-testid="stSidebar"] [data-testid="stCaptionContainer"] p,
        [data-testid="stSidebar"] [data-testid="stCheckbox"] label p,
        [data-testid="stSidebarHeader"] button {
            color: #FFFFFF;
        }

        .safestay-hero {
            display: flex;
            flex-direction: column;
            align-items: center;
            justify-content: center;
            min-height: clamp(16rem, 34vw, 23rem);
            margin-bottom: 1.25rem;
            padding: 1.5rem;
            text-align: center;
            color: #FFFFFF;
            background-color: #532760;
            background-image:
                radial-gradient(ellipse at center, rgba(34, 12, 50, 0.58), rgba(34, 12, 50, 0.12) 72%),
                url("./app/static/seattle-pixel-sunset.png");
            background-position: center, 24% top;
            background-repeat: no-repeat;
            background-size: cover;
            border: 1px solid rgba(88, 38, 104, 0.24);
            border-radius: 22px;
            box-shadow: 0 14px 32px rgba(64, 28, 83, 0.20);
        }

        .safestay-hero h1 {
            margin: 0;
            padding: 0;
            color: #FFFFFF;
            font-size: clamp(3.25rem, 8vw, 6rem);
            font-weight: 800;
            letter-spacing: -0.035em;
            line-height: 1;
            text-shadow: 0 3px 20px rgba(26, 9, 43, 0.75);
        }

        .safestay-hero p {
            margin: 0.65rem 0 0;
            color: #FFFFFF;
            font-size: clamp(1rem, 2vw, 1.25rem);
            font-weight: 600;
            text-shadow: 0 2px 8px rgba(26, 9, 43, 0.85);
        }

        [data-testid="stChatMessage"],
        [data-testid="stExpander"],
        [data-testid="stForm"],
        [data-testid="stMetric"] {
            border: 1px solid var(--ss-border);
            border-radius: 20px;
            background: var(--ss-paper);
            box-shadow: var(--ss-card-shadow);
        }

        [data-testid="stChatMessage"] {
            padding: 1rem 1.15rem;
            margin-bottom: 0.9rem;
        }

        [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {
            margin-left: 8%;
            background: var(--ss-blush);
        }

        [data-testid="stChatMessageAvatarAssistant"] {
            display: grid;
            width: 2.7rem;
            height: 2.7rem;
            place-items: center;
            color: #FFFFFF;
            background: var(--ss-berry);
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
            color: var(--ss-berry);
            background: var(--ss-blush);
            border: 1px solid var(--ss-border);
            border-radius: 999px;
            font-weight: 600;
        }

        .incident-note {
            margin: 0.6rem 0 1rem;
            padding: 0.8rem 1rem;
            color: var(--ss-muted);
            background: var(--ss-lavender);
            border: 1px solid var(--ss-border);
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
            background: var(--ss-berry);
        }

        .map-legend-dot.attraction {
            background: var(--ss-coral);
        }

        [data-testid="stAppViewContainer"] [role="tablist"] {
            gap: 0.6rem;
            border-bottom: 0;
        }

        [data-testid="stAppViewContainer"] [role="tab"] {
            height: auto;
            padding: 0.55rem 1.15rem;
            color: var(--ss-ink);
            background: var(--ss-paper);
            border: 1px solid var(--ss-border);
            border-radius: 999px;
        }

        [data-testid="stAppViewContainer"] [role="tab"][aria-selected="true"] {
            color: #FFFFFF;
            background: var(--ss-berry);
            border-color: var(--ss-berry);
        }

        [role="tablist"] [data-baseweb="tab-highlight"],
        [role="tablist"] [data-baseweb="tab-border"],
        [role="tablist"] .react-aria-SelectionIndicator {
            display: none;
        }

        [data-testid="stSidebar"] [data-testid="stButton"] > button {
            width: 100%;
            border-radius: 14px;
            border-color: var(--ss-border);
            background: var(--ss-paper);
        }

        [data-testid="stChatInput"] [data-baseweb="textarea"],
        [data-testid="stChatInput"]:not(:has([data-baseweb="textarea"])) > div:first-child {
            background: var(--ss-paper) !important;
            border: 1px solid var(--ss-border) !important;
            border-radius: 22px !important;
            box-shadow: var(--ss-card-shadow);
        }

        [data-testid="stChatInput"] button {
            color: #FFFFFF !important;
            background: var(--ss-berry) !important;
            border-radius: 50% !important;
        }

        [data-testid="stChatInput"] button:disabled {
            color: var(--ss-muted) !important;
            background: var(--ss-lavender) !important;
        }

        @media (max-width: 600px) {
            [data-testid="stAppViewBlockContainer"],
            .main .block-container {
                padding-right: 1rem;
                padding-left: 1rem;
            }
        }

        #MainMenu,
        footer {
            visibility: hidden;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
