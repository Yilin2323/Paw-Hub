"""Paw Hub's SQLite-backed LangGraph assistant."""

import os
from functools import cache
from pathlib import Path
from threading import Lock

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langchain.messages import HumanMessage, SystemMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Overwrite
from langgraph.graph import END, START, MessagesState, StateGraph

load_dotenv()
GUIDE = Path(__file__).with_name("SKILL.md").read_text(encoding="utf-8")


@cache  # to reuse the model object after it is initialized, so the application does not need to create it for every message.
def get_model():
    if not os.getenv("OPENAI_API_MODEL") or not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("Missing OpenAI configuration")
    return init_chat_model(
        model=os.getenv("OPENAI_API_MODEL"),
        api_key=os.getenv("OPENAI_API_KEY"),
        base_url=os.getenv("OPENAI_API_URL") or None,
        model_provider="openai",
        temperature=0.5,
        max_tokens=100,
        timeout=20,
        max_retries=0,
    )


CHECKPOINT_DB = Path(__file__).resolve().parents[1] / "chatbot.sqlite"
# Serialize overlapping requests from the same account in the Flask process.
_thread_locks = [Lock() for _ in range(64)]


class ChatState(MessagesState):
    question: str
    role: str


# Define node
def answer(state: ChatState):
    prompt = SystemMessage(content=f"{GUIDE}\nSigned-in role: {state['role']}")
    question = HumanMessage(content=state["question"])
    history = state.get("messages", [])[-6:]

    # Sent the prompt, history, and question to the model to generate a response.
    reply = get_model().invoke([prompt, *history, question])
    if not reply.text.strip():
        raise RuntimeError("Empty assistant response")
    # Only successful exchanges enter the rolling three-pair context
    # append the new question with the past assistant reply to the conversation history, keeping only the last 6 messages (3 pairs of question and answer) to maintain context without exceeding memory limits.
    return {"messages": Overwrite([*history, question, reply][-6:])}


builder = StateGraph(ChatState)
builder.add_node("answer", answer)
builder.add_edge(START, "answer")
builder.add_edge("answer", END)


# Checkpointing is done in the same thread as the request to avoid race conditions.
def reply_to(message, role, user_id):
    thread_id = f"{role}:{user_id}"
    config = {"configurable": {"thread_id": thread_id}}
    with _thread_locks[hash(thread_id) % len(_thread_locks)]:
        with SqliteSaver.from_conn_string(str(CHECKPOINT_DB)) as saver:
            graph = builder.compile(
                checkpointer=saver
            )  # Compile the state graph with a SQLite checkpointer to persist conversation state across requests.
            result = graph.invoke({"question": message, "role": role}, config)
    return result["messages"][-1].text.strip()
