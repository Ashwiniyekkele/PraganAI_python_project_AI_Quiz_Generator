import json, re, sqlite3
from datetime import datetime

import anthropic
import streamlit as st

st.set_page_config(page_title="AI Quiz Generator", page_icon="🧠")

MODEL = "claude-sonnet-5-5"
DB = "quiz.db"
N = 10

PROMPT = """Act as an experienced teacher.
Generate exactly 10 MCQs on the following topic/text:

{topic}

Difficulty: {level}

Return ONLY valid JSON (no markdown, no commentary) in this format:
{{"questions": [
  {{"question": "...",
    "options": ["...", "...", "...", "..."],
    "correct_answer": "<must be exactly one of the 4 options, copied verbatim>",
    "explanation": "..."}}
]}}
Provide exactly 4 options per question. Do not prefix options with A/B/C/D."""


# ---------- Database ----------
def init_db():
    con = sqlite3.connect(DB)
    con.execute("""CREATE TABLE IF NOT EXISTS quizzes(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        topic TEXT, questions_json TEXT, created_at TEXT)""")
    con.execute("""CREATE TABLE IF NOT EXISTS results(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        quiz_id INTEGER, answers_json TEXT, score INTEGER, submitted_at TEXT)""")
    con.commit()
    con.close()


init_db()


# ---------- Backend logic ----------
@st.cache_resource
def get_client():
    return anthropic.Anthropic(api_key=st.secrets["ANTHROPIC_API_KEY"])


def validate(qs):
    if len(qs) != N:
        raise ValueError(f"Expected {N} questions, got {len(qs)}")
    for q in qs:
        if len(q["options"]) != 4 or q["correct_answer"] not in q["options"]:
            raise ValueError("Malformed question")


def generate_quiz(topic, level):
    """Equivalent of POST /generate-quiz"""
    last_err = None
    for _ in range(2):  # one retry if JSON is malformed
        resp = get_client().messages.create(
            model=MODEL,
            max_tokens=4000,
            messages=[{"role": "user",
                       "content": PROMPT.format(topic=topic, level=level)}],
        )
        text = resp.content[0].text.strip()
        text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
        try:
            qs = json.loads(text)["questions"]
            validate(qs)
            con = sqlite3.connect(DB)
            cur = con.execute(
                "INSERT INTO quizzes(topic, questions_json, created_at) VALUES(?,?,?)",
                (topic[:200], json.dumps(qs), datetime.now().isoformat()),
            )
            con.commit()
            qid = cur.lastrowid
            con.close()
            return qid, qs
        except Exception as e:
            last_err = e
    raise RuntimeError(f"Could not generate a valid quiz: {last_err}")


def submit_quiz(quiz_id, answers):
    """Equivalent of POST /submit-quiz"""
    con = sqlite3.connect(DB)
    row = con.execute("SELECT questions_json FROM quizzes WHERE id=?",
                      (quiz_id,)).fetchone()
    qs = json.loads(row[0])
    score = sum(a == q["correct_answer"] for q, a in zip(qs, answers))
    con.execute(
        "INSERT INTO results(quiz_id, answers_json, score, submitted_at) VALUES(?,?,?,?)",
        (quiz_id, json.dumps(answers), score, datetime.now().isoformat()),
    )
    con.commit()
    con.close()
    return score


# ---------- UI ----------
st.title("🧠 AI Quiz Generator")
st.caption("Enter a topic or paste a paragraph to get 10 MCQs.")

ss = st.session_state
ss.setdefault("quiz", None)
ss.setdefault("qid", None)
ss.setdefault("answers", None)
ss.setdefault("score", None)

topic = st.text_area("Topic or paragraph", placeholder="e.g. Photosynthesis", height=120)
level = st.selectbox("Difficulty", ["Easy", "Medium", "Hard"], index=1)

if st.button("Generate Quiz", type="primary"):
    if not topic.strip():
        st.error("Please enter a topic or paragraph.")
    else:
        with st.spinner("Generating questions..."):
            try:
                ss.qid, ss.quiz = generate_quiz(topic.strip(), level)
                ss.answers, ss.score = None, None
                for i in range(N):          # clear old radio selections
                    ss.pop(f"q{i}", None)
            except Exception as e:
                st.error(str(e))

# Quiz form
if ss.quiz and ss.score is None:
    st.success(f"Quiz #{ss.qid} generated. Answer all questions and submit.")
    with st.form("quiz_form"):
        for i, q in enumerate(ss.quiz):
            st.radio(f"Q{i+1}. {q['question']}", q["options"], index=None, key=f"q{i}")
        submitted = st.form_submit_button("Submit Answers", type="primary")
    if submitted:
        answers = [ss.get(f"q{i}") for i in range(N)]
        if any(a is None for a in answers):
            st.error("Please answer all 10 questions before submitting.")
        else:
            ss.answers = answers
            ss.score = submit_quiz(ss.qid, answers)
            st.rerun()

# Score page
if ss.quiz and ss.score is not None:
    st.header(f"🎯 Score: {ss.score}/{N} ({ss.score * 10}%)")
    for i, (q, a) in enumerate(zip(ss.quiz, ss.answers), 1):
        ok = a == q["correct_answer"]
        st.markdown(f"**Q{i}. {q['question']}** {'✅' if ok else '❌'}")
        st.write(f"Your answer: {a}")
        if not ok:
            st.write(f"Correct answer: {q['correct_answer']}")
        st.info(f"💡 {q['explanation']}")
    if st.button("Take another quiz"):
        ss.quiz = ss.qid = ss.answers = ss.score = None
        st.rerun()
