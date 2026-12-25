"""Deliberately buggy FastAPI service for demoing `mcpfuzz api`.

    uvicorn examples.buggy_api:app --port 8000
    mcpfuzz api http://localhost:8000 --allow-mutating
"""
from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="buggy-api")
RATES = {"usd": 1.0, "eur": 0.92, "gbp": 0.79}


@app.get("/convert", summary="Convert an amount between currencies")
def convert(amount: float, from_currency: str, to_currency: str):
    # BUG: unknown currencies raise KeyError -> HTTP 500
    return {"result": amount / RATES[from_currency.lower()] * RATES[to_currency.lower()]}


@app.get("/greet", summary="Greet someone")
def greet(name: str):
    return {"message": f"Hello {name}!"}  # BUG: reflects input verbatim


@app.get("/items/{item_id}", summary="Fetch an item")
def get_item(item_id: int):
    if item_id == 0:
        raise RuntimeError("boom")  # BUG: unhandled
    return {"id": item_id, "name": f"item-{item_id}"}


class Order(BaseModel):
    quantity: int
    note: str = ""


@app.post("/orders", summary="Create an order")
def create_order(order: Order):
    return {"status": "created", "quantity": order.quantity}  # BUG: negative quantity accepted
