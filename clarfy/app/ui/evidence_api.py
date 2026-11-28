"""订单图片上传与读取接口（演示身份由 user_id 选择）。"""
import asyncio
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from ..config import business_now
from ..tools import ToolContext
from ..validators.common import ValidationFailure, owned_order


class UploadImage(BaseModel):
    user_id: str = Field(min_length=1, max_length=32)
    order_id: str = Field(min_length=1, max_length=80)
    image_base64: str = Field(min_length=1, max_length=11_184_812)


def build_evidence_router(agent):
    router = APIRouter(prefix="/api/evidence")

    def context(user_id):
        return ToolContext(now=business_now(), orders=agent.orders, policies=agent.policies,
                           user_id=user_id, evidence_store=agent.evidence)

    @router.post("/upload")
    async def upload(payload: UploadImage):
        try:
            order = owned_order({"order_id": payload.order_id}, context(payload.user_id))
            record = await asyncio.to_thread(agent.evidence.add, payload.image_base64,
                                             payload.user_id, order["order_id"])
            return {"ok": True, "data": record}
        except ValidationFailure as exc:
            raise HTTPException(status_code=422, detail=exc.result()) from exc

    @router.get("/order/{order_id}")
    async def list_images(order_id: str, user_id: str):
        try:
            order = owned_order({"order_id": order_id}, context(user_id))
            return {"ok": True, "data": {"order_id": order["order_id"],
                "images": await asyncio.to_thread(agent.evidence.for_order, user_id, order["order_id"])}}
        except ValidationFailure as exc:
            raise HTTPException(status_code=422, detail=exc.result()) from exc

    @router.get("/order/{order_id}/{evidence_id}")
    async def get_image(order_id: str, evidence_id: str, user_id: str):
        try:
            owned_order({"order_id": order_id}, context(user_id))
            _, path = agent.evidence.get(evidence_id, user_id, order_id)
            return FileResponse(path, headers={"Cache-Control": "no-store"})
        except ValidationFailure as exc:
            raise HTTPException(status_code=422, detail=exc.result()) from exc

    return router
