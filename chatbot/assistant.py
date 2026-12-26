"""Paw Hub's stateless LangGraph assistant."""
import os
from functools import cache
from pathlib import Path

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langchain.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.graph import END, START, MessagesState, StateGraph

load_dotenv()
GUIDE = Path(__file__).with_name("SKILL.md").read_text(encoding="utf-8")


@cache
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


def answer(state: MessagesState):
    return {"messages": [get_model().invoke(state["messages"])]}


builder = StateGraph(MessagesState)
builder.add_node("answer", answer)
builder.add_edge(START, "answer")
builder.add_edge("answer", END)
graph = builder.compile()


def reply_to(message, role, history):
    messages = [SystemMessage(content=f"{GUIDE}\nSigned-in role: {role}")]
    for question, reply in history:
        messages.extend([HumanMessage(content=question), AIMessage(content=reply)])
    messages.append(HumanMessage(content=message))
    result = graph.invoke({"messages": messages})
    text = result["messages"][-1].text.strip()
    if not text:
        raise RuntimeError("Empty assistant response")
    return text
