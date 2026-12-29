from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.core.exceptions import DuplicateResourceError, ResourceNotFoundError
from app.models.patient import Patient
from app.repositories.patient_repository import PatientRepository
from app.schemas.patient import PatientCreate, PatientUpdate

class PatientService:
    def __init__(self, repository: PatientRepository | None = None):
        self.repository = repository or PatientRepository()
    def create_patient(self, db: Session, data: PatientCreate, owner_user_id: int) -> Patient:
        email = str(data.email).lower()
        if self.repository.get_by_email(db, email, owner_user_id):
            raise DuplicateResourceError("A patient with this email already exists.")
        try: return self.repository.create(db, data, owner_user_id)
        except IntegrityError as exc:
            db.rollback()
            raise DuplicateResourceError("A patient with this email already exists.") from exc
    def list_patients(self, db: Session, owner_user_id: int, skip: int = 0, limit: int = 50):
        return self.repository.list(db, owner_user_id, skip, limit)
    def get_patient(self, db: Session, patient_id: int, owner_user_id: int) -> Patient:
        obj = self.repository.get_by_id(db, patient_id, owner_user_id)
        if obj is None: raise ResourceNotFoundError("Patient not found.")
        return obj
    def get_my_patient(self, db: Session, owner_user_id: int) -> Patient:
        obj = self.repository.get_by_owner(db, owner_user_id)
        if obj is None:
            raise ResourceNotFoundError("Patient profile not found.")
        return obj
    def upsert_my_patient(self, db: Session, data: PatientUpdate, owner_user_id: int, default_name: str, default_email: str) -> Patient:
        existing = self.repository.get_by_owner(db, owner_user_id)
        if existing is not None:
            return self.update_patient(db, existing.id, data, owner_user_id)
        updates = data.model_dump(exclude_unset=True)
        create_payload = PatientCreate(
            full_name=updates.get("full_name") or default_name,
            email=updates.get("email") or default_email,
            age=updates["age"] if updates.get("age") is not None else 0,
            gender=updates.get("gender") or "prefer_not_to_say",
            blood_group=updates.get("blood_group"),
            height_cm=updates.get("height_cm"),
            weight_kg=updates.get("weight_kg"),
            emergency_contact_name=updates.get("emergency_contact_name"),
            emergency_contact_relation=updates.get("emergency_contact_relation"),
            emergency_contact_phone=updates.get("emergency_contact_phone"),
            chronic_conditions=updates.get("chronic_conditions") or [],
            current_medications=updates.get("current_medications") or [],
            preferred_language=updates.get("preferred_language") or "en",
            preferred_consultation_mode=updates.get("preferred_consultation_mode") or "any",
            abha_id=updates.get("abha_id"),
        )
        return self.create_patient(db, create_payload, owner_user_id)
    def update_patient(self, db: Session, patient_id: int, data: PatientUpdate, owner_user_id: int) -> Patient:
        obj = self.get_patient(db, patient_id, owner_user_id)
        updates = data.model_dump(exclude_unset=True)
        if updates.get("email") is not None:
            existing = self.repository.get_by_email(db, str(updates["email"]).lower(), owner_user_id)
            if existing and existing.id != patient_id:
                raise DuplicateResourceError("A patient with this email already exists.")
        try: return self.repository.update(db, obj, data)
        except IntegrityError as exc:
            db.rollback()
            raise DuplicateResourceError("A patient with this email already exists.") from exc
    def delete_patient(self, db: Session, patient_id: int, owner_user_id: int) -> None:
        self.repository.delete(db, self.get_patient(db, patient_id, owner_user_id))
