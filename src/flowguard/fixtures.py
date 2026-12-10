"""Synthetic, isolated contract fixtures with optional non-security regressions."""

import asyncio
from collections import defaultdict
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from .models import Fixture


class Identity(BaseModel):
    name: str = Field(min_length=2, max_length=30)


class User(BaseModel):
    user_id: str


class Token(BaseModel):
    token: str


class Cart(BaseModel):
    cart_id: str


class Product(BaseModel):
    sku: str
    price: int = Field(gt=0)


class Quantity(BaseModel):
    quantity: int = Field(ge=1, le=5)


class Line(BaseModel):
    cart_id: str
    quantity: int = Field(ge=1, le=5)


class Order(BaseModel):
    order_id: str
    total: int = Field(ge=0)


class Payment(BaseModel):
    paid: bool


class Amount(BaseModel):
    amount: int = Field(ge=1, le=100)


class Account(BaseModel):
    account_id: str
    balance: int = Field(ge=0)


class Transaction(BaseModel):
    transaction_id: str
    balance: int = Field(ge=0)


class History(BaseModel):
    count: int = Field(ge=0)


class Project(BaseModel):
    project_id: str


class Task(BaseModel):
    task_id: str
    status: str


class Transition(BaseModel):
    status: str = Field(pattern="^(active|done)$")


def make_fixture(
    name: Fixture, fault: str | None = None, latency: float = 0
) -> FastAPI:
    app = FastAPI(title=name, version="1.0")
    users = set()
    bearer = HTTPBearer(auto_error=False)

    async def auth(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> str:
        if credentials is None or credentials.credentials not in users:
            raise HTTPException(401, "Fixture session required")
        return credentials.credentials

    @app.middleware("http")
    async def delay(request: Request, call_next):
        if latency:
            await asyncio.sleep(latency)
        return await call_next(request)

    @app.post(
        "/users", operation_id="create_user", response_model=User, status_code=201
    )
    async def create_user(payload: Identity):
        key = f"user-{payload.name}"
        if key in users:
            raise HTTPException(409, "User already exists")
        users.add(key)
        return User(user_id=key)

    @app.post("/sessions/{user_id}", operation_id="login", response_model=Token)
    async def login(user_id: str, payload: Identity):
        if user_id != f"user-{payload.name}" or user_id not in users:
            raise HTTPException(401, "Unknown fixture identity")
        return Token(token=user_id)

    if name == "ecommerce":
        install_shop(app, auth, fault)
    elif name == "banking":
        install_bank(app, auth, fault)
    else:
        install_tasks(app, auth, fault)
    return app


def owned(records, key, user):
    record = records.get(key)
    if record is None:
        raise HTTPException(404, "Record not found")
    if record[0] != user:
        raise HTTPException(403, "Record belongs to another user")
    return record[1]


def install_shop(app, auth, fault):
    carts = {}
    orders = {}
    paid = set()

    @app.get("/products", operation_id="products", response_model=Product)
    async def products():
        if fault in {"all", "products"}:
            return JSONResponse({"sku": "pen"})
        return Product(sku="pen", price=5)

    @app.post(
        "/carts", operation_id="create_cart", response_model=Cart, status_code=201
    )
    async def create_cart(user: str = Depends(auth)):
        key = f"cart-{len(carts)}"
        carts[key] = (user, 0)
        return Cart(cart_id=key)

    @app.put("/carts/{cart_id}/line", operation_id="line", response_model=Line)
    async def set_line(cart_id: str, payload: Quantity, user: str = Depends(auth)):
        owned(carts, cart_id, user)
        carts[cart_id] = (user, payload.quantity)
        if fault in {"all", "line"}:
            return JSONResponse({"cart_id": cart_id, "quantity": -1})
        return Line(cart_id=cart_id, quantity=payload.quantity)

    @app.post(
        "/carts/{cart_id}/orders",
        operation_id="order",
        response_model=Order,
        status_code=201,
    )
    async def place_order(cart_id: str, user: str = Depends(auth)):
        quantity = owned(carts, cart_id, user)
        if not quantity:
            raise HTTPException(409, "Cart is empty")
        key = f"order-{len(orders)}"
        orders[key] = (user, quantity * 5)
        return Order(order_id=key, total=quantity * 5)

    @app.get("/orders/{order_id}", operation_id="get_order", response_model=Order)
    async def get_order(order_id: str, user: str = Depends(auth)):
        return Order(
            order_id=order_id,
            total=owned(orders, order_id, user) + int(fault in {"all", "get_order"}),
        )

    @app.post("/orders/{order_id}/payment", operation_id="pay", response_model=Payment)
    async def pay(order_id: str, user: str = Depends(auth)):
        owned(orders, order_id, user)
        paid.add(order_id)
        return Payment(paid=order_id in paid)


def install_bank(app, auth, fault):
    accounts = {}
    history = defaultdict(list)

    @app.post(
        "/accounts",
        operation_id="create_account",
        response_model=Account,
        status_code=201,
        responses={
            201: {
                "links": {
                    "transferDestination": {
                        "operationId": "transfer",
                        "parameters": {
                            "path.destination_id": "$response.body#/account_id"
                        },
                    }
                }
            }
        },
    )
    async def create_account(user: str = Depends(auth)):
        key = f"account-{len(accounts)}"
        accounts[key] = (user, 0)
        if fault in {"all", "create_account"}:
            return JSONResponse({"account_id": key, "balance": 0}, status_code=200)
        return Account(account_id=key, balance=0)

    def post_transaction(key, user, balance, duplicate=False):
        accounts[key] = (user, balance)
        tx = f"tx-{len(history[key])}"
        history[key].append(tx)
        if duplicate:
            history[key].append(tx)
        return Transaction(transaction_id=tx, balance=balance)

    @app.post(
        "/accounts/{account_id}/deposit",
        operation_id="deposit",
        response_model=Transaction,
    )
    async def deposit(account_id: str, payload: Amount, user: str = Depends(auth)):
        balance = owned(accounts, account_id, user)
        return post_transaction(
            account_id,
            user,
            balance + payload.amount,
            duplicate=fault in {"all", "history"},
        )

    @app.post(
        "/accounts/{account_id}/withdraw",
        operation_id="withdraw",
        response_model=Transaction,
    )
    async def withdraw(account_id: str, payload: Amount, user: str = Depends(auth)):
        balance = owned(accounts, account_id, user)
        if balance < payload.amount:
            raise HTTPException(409, "Insufficient balance")
        return post_transaction(
            account_id,
            user,
            balance - payload.amount + int(fault in {"all", "withdraw"}),
        )

    @app.post(
        "/accounts/{account_id}/transfer/{destination_id}",
        operation_id="transfer",
        response_model=Transaction,
    )
    async def transfer(
        account_id: str, destination_id: str, payload: Amount, user: str = Depends(auth)
    ):
        balance = owned(accounts, account_id, user)
        destination = owned(accounts, destination_id, user)
        if balance < payload.amount or account_id == destination_id:
            raise HTTPException(409, "Invalid transfer")
        post_transaction(destination_id, user, destination + payload.amount)
        return post_transaction(account_id, user, balance - payload.amount)

    @app.get(
        "/accounts/{account_id}/history", operation_id="history", response_model=History
    )
    async def get_history(account_id: str, user: str = Depends(auth)):
        owned(accounts, account_id, user)
        return History(count=len(history[account_id]))

    @app.get(
        "/accounts/{account_id}", operation_id="get_account", response_model=Account
    )
    async def get_account(account_id: str, user: str = Depends(auth)):
        return Account(account_id=account_id, balance=owned(accounts, account_id, user))


def install_tasks(app, auth, fault):
    projects = {}
    tasks = {}

    @app.post(
        "/projects",
        operation_id="create_project",
        response_model=Project,
        status_code=201,
    )
    async def create_project(payload: Identity, user: str = Depends(auth)):
        key = f"project-{len(projects)}"
        projects[key] = (user, payload.name)
        return Project(project_id=key)

    @app.get(
        "/projects/{project_id}", operation_id="get_project", response_model=Project
    )
    async def get_project(project_id: str, user: str = Depends(auth)):
        owned(projects, project_id, user)
        if fault in {"all", "get_project"}:
            return JSONResponse({})
        return Project(project_id=project_id)

    @app.post(
        "/projects/{project_id}/tasks",
        operation_id="create_task",
        response_model=Task,
        status_code=201,
    )
    async def create_task(
        project_id: str, payload: Identity, user: str = Depends(auth)
    ):
        owned(projects, project_id, user)
        key = f"task-{len(tasks)}"
        tasks[key] = (user, "todo")
        return Task(task_id=key, status="todo")

    @app.patch("/tasks/{task_id}", operation_id="transition", response_model=Task)
    async def transition(task_id: str, payload: Transition, user: str = Depends(auth)):
        current = owned(tasks, task_id, user)
        if (current, payload.status) not in {("todo", "active"), ("active", "done")}:
            raise HTTPException(409, "Invalid transition")
        new_status = current if fault in {"all", "transition"} else payload.status
        tasks[task_id] = (user, new_status)
        return Task(task_id=task_id, status=new_status)

    @app.get("/tasks/{task_id}", operation_id="get_task", response_model=Task)
    async def get_task(task_id: str, user: str = Depends(auth)):
        result = Task(task_id=task_id, status=owned(tasks, task_id, user))
        if fault in {"all", "get_task"}:
            return JSONResponse(result.model_dump(), status_code=202)
        return result
