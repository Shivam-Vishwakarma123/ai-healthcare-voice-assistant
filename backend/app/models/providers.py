from datetime import datetime, time

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, Time, JSON, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class Hospital(Base):
    __tablename__ = "hospitals"
    __table_args__ = (
        Index("idx_hospitals_geo_lookup", "country_code", "verification_status", "latitude", "longitude"),
        Index("idx_hospitals_country_postal", "country_code", "postal_code_normalized"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(180), nullable=False, index=True)
    city: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    state: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False, default="IN", server_default="IN", index=True)
    postal_code: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    postal_code_normalized: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    digital_address_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    admin_area_1: Mapped[str | None] = mapped_column(String(100), nullable=True)
    admin_area_2: Mapped[str | None] = mapped_column(String(100), nullable=True)
    locality: Mapped[str | None] = mapped_column(String(100), nullable=True)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    geocode_source: Mapped[str | None] = mapped_column(String(40), nullable=True)
    geocode_precision: Mapped[str | None] = mapped_column(String(24), nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="Asia/Kolkata", server_default="Asia/Kolkata")
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="INR", server_default="INR")
    is_emergency_capable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"), index=True)
    departments: Mapped[str] = mapped_column(Text, nullable=False, default="General Medicine")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    address: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    website: Mapped[str | None] = mapped_column(String(255), nullable=True)
    verified: Mapped[bool] = mapped_column(default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"), nullable=False)
    verification_status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Doctor(Base):
    __tablename__ = "doctors"
    __table_args__ = (
        Index(
            "idx_doctors_active_verified",
            "hospital_id",
            "specialty",
            postgresql_where=text("is_active = true AND verification_status = 'verified'"),
            sqlite_where=text("is_active = 1 AND verification_status = 'verified'"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hospital_id: Mapped[int | None] = mapped_column(ForeignKey("hospitals.id", ondelete="SET NULL"), nullable=True, index=True)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    specialty: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    languages: Mapped[str] = mapped_column(String(255), nullable=False, default="English")
    fee_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    verified: Mapped[bool] = mapped_column(default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(default=True, nullable=False)
    experience_years: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    consultation_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="in_person")
    bio: Mapped[str] = mapped_column(Text, nullable=False, default="")
    specialties: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    language_list: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    consultation_types: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    verification_status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    qualifications: Mapped[list["DoctorQualification"]] = relationship(
        back_populates="doctor", cascade="all, delete-orphan", order_by="DoctorQualification.id"
    )
    schedules: Mapped[list["DoctorSchedule"]] = relationship(
        back_populates="doctor", cascade="all, delete-orphan", order_by="DoctorSchedule.day_of_week"
    )


class DoctorQualification(Base):
    __tablename__ = "doctor_qualifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id", ondelete="CASCADE"), nullable=False, index=True)
    degree: Mapped[str] = mapped_column(String(120), nullable=False)
    institution: Mapped[str] = mapped_column(String(180), nullable=False)
    completion_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    verification_status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    doctor: Mapped[Doctor] = relationship(back_populates="qualifications")


class DoctorSchedule(Base):
    __tablename__ = "doctor_schedules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id", ondelete="CASCADE"), nullable=False, index=True)
    day_of_week: Mapped[int] = mapped_column(Integer, nullable=False)
    starts_at: Mapped[time] = mapped_column(Time(), nullable=False)
    ends_at: Mapped[time] = mapped_column(Time(), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="Asia/Kolkata")
    consultation_type: Mapped[str] = mapped_column(String(32), nullable=False, default="in_person")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    doctor: Mapped[Doctor] = relationship(back_populates="schedules")


class Appointment(Base):
    __tablename__ = "appointments"
    __table_args__ = (
        Index("idx_appts_hosp_status_sched", "hospital_id", "status", "scheduled_for"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id", ondelete="CASCADE"), nullable=False, index=True)
    hospital_id: Mapped[int | None] = mapped_column(ForeignKey("hospitals.id", ondelete="SET NULL"), nullable=True, index=True)
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    consultation_type: Mapped[str] = mapped_column(String(32), nullable=False, default="in_person")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="scheduled")
    acceptance_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="not_required", server_default="not_required", index=True
    )
    acceptance_sla_deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    doctor_decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    doctor_decision_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    pre_visit_conversation_id: Mapped[int | None] = mapped_column(
        ForeignKey("assistant_conversations.id", ondelete="SET NULL"), nullable=True
    )
    pre_visit_report_id: Mapped[int | None] = mapped_column(
        ForeignKey("medical_reports.id", ondelete="SET NULL"), nullable=True
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AppointmentSlotLock(Base):
    __tablename__ = "appointment_slot_locks"
    __table_args__ = (
        UniqueConstraint("doctor_id", "slot_start", name="uq_appointment_slot_doctor_start"),
        UniqueConstraint("appointment_id", "slot_start", name="uq_appointment_slot_appointment_start"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    appointment_id: Mapped[int] = mapped_column(ForeignKey("appointments.id", ondelete="CASCADE"), nullable=False, index=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id", ondelete="CASCADE"), nullable=False, index=True)
    slot_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AppointmentCommand(Base):
    __tablename__ = "appointment_commands"
    __table_args__ = (
        UniqueConstraint("actor_user_id", "idempotency_key", name="uq_appointment_command_actor_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    actor_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    operation: Mapped[str] = mapped_column(String(20), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    appointment_id: Mapped[int] = mapped_column(
        ForeignKey("appointments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AppointmentEvent(Base):
    __tablename__ = "appointment_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    appointment_id: Mapped[int] = mapped_column(ForeignKey("appointments.id", ondelete="CASCADE"), nullable=False, index=True)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    event_type: Mapped[str] = mapped_column(String(20), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    to_status: Mapped[str] = mapped_column(String(20), nullable=False)
    previous_scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
