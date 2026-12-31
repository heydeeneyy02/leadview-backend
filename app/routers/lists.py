from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.database import get_db
from app.dependencies import get_current_user
from app.models import Lead, SavedList, SavedListItem, User
from app.schemas import SavedListCreate, SavedListItemAdd, SavedListOut

router = APIRouter(prefix="/api/lists", tags=["Saved Lists"])


def _to_list_out(saved_list: SavedList) -> SavedListOut:
    return SavedListOut(
        id=saved_list.id,
        name=saved_list.name,
        description=saved_list.description,
        lead_ids=[item.lead_id for item in saved_list.items],
        created_at=saved_list.created_at,
    )


@router.get("", response_model=list[SavedListOut])
def get_lists(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[SavedListOut]:
    rows = (
        db.execute(
            select(SavedList)
            .where(SavedList.user_id == current_user.id)
            .options(selectinload(SavedList.items))
            .order_by(SavedList.created_at.desc(), SavedList.id.desc())
        )
        .scalars()
        .all()
    )
    return [_to_list_out(r) for r in rows]


@router.post("", response_model=SavedListOut, status_code=status.HTTP_201_CREATED)
def create_list(
    payload: SavedListCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SavedListOut:
    new_list = SavedList(
        user_id=current_user.id,
        name=payload.name.strip(),
        description=payload.description.strip() if payload.description else None,
    )
    db.add(new_list)
    db.commit()
    db.refresh(new_list)
    return SavedListOut(
        id=new_list.id,
        name=new_list.name,
        description=new_list.description,
        lead_ids=[],
        created_at=new_list.created_at,
    )


@router.delete("/{list_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_list(
    list_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Response:
    saved_list = db.execute(
        select(SavedList).where(
            SavedList.id == list_id,
            SavedList.user_id == current_user.id,
        )
    ).scalar_one_or_none()
    if saved_list is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Saved list not found")

    db.delete(saved_list)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{list_id}/items", response_model=SavedListOut, status_code=status.HTTP_201_CREATED)
def add_list_item(
    list_id: int,
    payload: SavedListItemAdd,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SavedListOut:
    saved_list = (
        db.execute(
            select(SavedList)
            .options(selectinload(SavedList.items))
            .where(
                SavedList.id == list_id,
                SavedList.user_id == current_user.id,
            )
        )
        .scalar_one_or_none()
    )
    if saved_list is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Saved list not found")

    lead = db.execute(
        select(Lead).where(
            Lead.id == payload.lead_id,
            Lead.user_id == current_user.id,
        )
    ).scalar_one_or_none()
    if lead is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")

    existing_item = db.execute(
        select(SavedListItem).where(
            SavedListItem.list_id == list_id,
            SavedListItem.lead_id == payload.lead_id,
        )
    ).scalar_one_or_none()

    if existing_item is None:
        db.add(SavedListItem(list_id=list_id, lead_id=payload.lead_id))
        db.commit()
        db.refresh(saved_list)

    updated_list = (
        db.execute(
            select(SavedList)
            .options(selectinload(SavedList.items))
            .where(
                SavedList.id == list_id,
                SavedList.user_id == current_user.id,
            )
        )
        .scalar_one()
    )
    return _to_list_out(updated_list)


@router.delete("/{list_id}/items/{lead_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_list_item(
    list_id: int,
    lead_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Response:
    saved_list = db.execute(
        select(SavedList).where(
            SavedList.id == list_id,
            SavedList.user_id == current_user.id,
        )
    ).scalar_one_or_none()
    if saved_list is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Saved list not found")

    item = db.execute(
        select(SavedListItem).where(
            SavedListItem.list_id == list_id,
            SavedListItem.lead_id == lead_id,
        )
    ).scalar_one_or_none()
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="List item not found")

    db.delete(item)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
