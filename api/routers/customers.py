"""Customers API Router."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db.database import Customer, Ticket, get_db
from pydantic import BaseModel
from typing import Optional

router = APIRouter()


class CustomerUpdate(BaseModel):
    is_vip: Optional[bool] = None
    subscription_tier: Optional[str] = None
    lifetime_value: Optional[float] = None


@router.get("")
async def list_customers(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Customer).order_by(Customer.created_at.desc()))
    customers = result.scalars().all()
    return [
        {
            "id": c.id,
            "email": c.email,
            "name": c.name,
            "is_vip": c.is_vip,
            "subscription_tier": c.subscription_tier,
            "lifetime_value": c.lifetime_value,
            "created_at": c.created_at.isoformat() if c.created_at else None,
        }
        for c in customers
    ]


@router.get("/{email}/tickets")
async def get_customer_tickets(email: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Ticket)
        .where(Ticket.customer_email == email)
        .order_by(Ticket.created_at.desc())
    )
    tickets = result.scalars().all()
    return [
        {
            "ticket_id": t.ticket_id,
            "category": t.category,
            "priority": t.priority,
            "status": t.status,
            "created_at": t.created_at.isoformat() if t.created_at else None,
        }
        for t in tickets
    ]


@router.patch("/{email}")
async def update_customer(
    email: str, payload: CustomerUpdate, db: AsyncSession = Depends(get_db)
):
    result = await db.execute(select(Customer).where(Customer.email == email))
    customer = result.scalar_one_or_none()
    if not customer:
        raise HTTPException(404, detail="Customer not found")

    if payload.is_vip is not None:
        customer.is_vip = payload.is_vip
    if payload.subscription_tier is not None:
        customer.subscription_tier = payload.subscription_tier
    if payload.lifetime_value is not None:
        customer.lifetime_value = payload.lifetime_value

    await db.commit()
    return {"email": email, "updated": True}
