"""Trusted fixture scenarios. A planner may propose an ordering of these steps."""

from dataclasses import dataclass

from .models import Assertion, Contract, Fixture, Kind, Ref, Step, Workflow

FIXTURES: tuple[Fixture, ...] = ("ecommerce", "banking", "tasks")


@dataclass(frozen=True)
class Case:
    workflow: Workflow
    domain_order: tuple[tuple[int, int], ...] = ()

    def ordered(self, order: list[int]) -> Workflow:
        return self.workflow.model_copy(
            update={"steps": [self.workflow.steps[i] for i in order]}
        )


def scenarios(fixture: Fixture, contract: Contract, count: int = 40) -> list[Case]:
    cases = []
    for index in range(count):
        variant = index % 10
        sample = index // 10 + 1
        identity = {"name": f"scenario-{index:03}"}
        login = Ref(variable="token")

        def step(
            op,
            status=200,
            *,
            body=None,
            path=None,
            capture=None,
            check=None,
            public=False,
        ):
            return Step(
                operation=op,
                method=contract.operations[op].method,
                status=status,
                body=body,
                path={k: Ref(variable=v) for k, v in (path or {}).items()},
                capture=capture or {},
                bearer=None if public else login,
                assertions=[
                    Assertion(field=k, equals=v) for k, v in (check or {}).items()
                ],
            )

        user = step(
            "create_user", 201, body=identity, capture={"user": "user_id"}, public=True
        )
        session = step(
            "login",
            body=identity,
            path={"user_id": "user"},
            capture={"token": "token"},
            public=True,
        )
        kind: Kind = "positive"
        causal = ()
        if variant == 0:
            steps = [user, session]
            kind = "authentication"
        elif fixture == "ecommerce":
            product = step("products", check={"price": 5}, public=True)
            cart = step("create_cart", 201, capture={"cart": "cart_id"})
            quantity = 5 if variant == 2 else sample
            line = step(
                "line",
                422 if variant == 3 else 200,
                body={"quantity": 0 if variant == 3 else quantity},
                path={"cart_id": "cart"},
            )
            order = step(
                "order", 201, path={"cart_id": "cart"}, capture={"order": "order_id"}
            )
            get_order = step(
                "get_order", path={"order_id": "order"}, check={"total": 5 * quantity}
            )
            pay = step("pay", path={"order_id": "order"}, check={"paid": True})
            end = {
                1: [line, order, get_order],
                2: [line, order, get_order, pay],
                3: [line],
                4: [line, order, pay],
                5: [line],
                6: [line, order],
                7: [line, order, pay, get_order],
                8: [step("order", 409, path={"cart_id": "cart"})],
                9: [line, order, get_order],
            }[variant]
            steps = [user, session, product, cart, *end]
            if order in steps:
                causal = ((steps.index(line), steps.index(order)),)
            kind = {2: "boundary", 3: "negative", 8: "negative"}.get(
                variant, "positive"
            )
        elif fixture == "banking":
            create = step("create_account", 201, capture={"account": "account_id"})
            path = {"account_id": "account"}
            deposit = step(
                "deposit",
                422 if variant == 3 else 200,
                body={
                    "amount": 0
                    if variant == 3
                    else (100 if variant == 2 else sample + 4)
                },
                path=path,
            )
            withdraw = step(
                "withdraw", body={"amount": sample}, path=path, check={"balance": 4}
            )
            history = step("history", path=path, check={"count": 1})
            get_account = step("get_account", path=path, check={"balance": sample + 4})
            second = step("create_account", 201, capture={"second": "account_id"})
            transfer = step(
                "transfer",
                body={"amount": sample},
                path={**path, "destination_id": "second"},
                check={"balance": 4},
            )
            end = {
                1: [deposit, history],
                2: [deposit, history],
                3: [deposit],
                4: [deposit, withdraw],
                5: [deposit, get_account],
                6: [deposit, second, transfer],
                7: [deposit, withdraw, step("history", path=path, check={"count": 2})],
                8: [step("withdraw", 409, body={"amount": sample}, path=path)],
                9: [
                    deposit,
                    second,
                    transfer,
                    step("history", path=path, check={"count": 2}),
                ],
            }[variant]
            steps = [user, session, create, *end]
            causal = tuple(
                (3, i)
                for i in range(4, len(steps))
                if steps[3] == deposit
                and steps[i].operation
                in {"history", "get_account", "withdraw", "transfer"}
            )
            if variant in {7, 9}:
                causal += ((len(steps) - 2, len(steps) - 1),)
            kind = {2: "boundary", 3: "negative", 8: "negative"}.get(
                variant, "positive"
            )
        else:
            project = step(
                "create_project", 201, body=identity, capture={"project": "project_id"}
            )
            project_path = {"project_id": "project"}
            task_path = {"task_id": "task"}
            get_project = step("get_project", path=project_path)
            task = step(
                "create_task",
                201,
                path=project_path,
                body=identity,
                capture={"task": "task_id"},
                check={"status": "todo"},
            )
            active = step(
                "transition",
                body={"status": "active"},
                path=task_path,
                check={"status": "active"},
            )
            done = step(
                "transition",
                body={"status": "done"},
                path=task_path,
                check={"status": "done"},
            )
            read = step("get_task", path=task_path, check={"status": "todo"})
            end = {
                1: [get_project],
                2: [task, read],
                3: [
                    task,
                    step("transition", 422, body={"status": "unknown"}, path=task_path),
                ],
                4: [task, active],
                5: [task, active, done],
                6: [get_project, task, read],
                7: [
                    task,
                    active,
                    step("get_task", path=task_path, check={"status": "active"}),
                ],
                8: [
                    task,
                    step("transition", 409, body={"status": "done"}, path=task_path),
                ],
                9: [
                    task,
                    active,
                    done,
                    step("get_task", path=task_path, check={"status": "done"}),
                ],
            }[variant]
            steps = [user, session, project, *end]
            if active in steps and steps[-1] != active:
                causal = tuple(
                    zip(range(4, len(steps) - 1), range(5, len(steps)), strict=True)
                )
            kind = {3: "negative", 8: "negative"}.get(variant, "positive")
        cases.append(
            Case(Workflow(id=f"{fixture}-{index:03}", kind=kind, steps=steps), causal)
        )
    return cases
