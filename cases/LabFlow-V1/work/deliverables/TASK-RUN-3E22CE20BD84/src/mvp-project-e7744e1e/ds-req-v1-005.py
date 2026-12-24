class ApiError(Exception):
    def __init__(self,status,message):
        super().__init__(message)
        self.status=status

class ReservationService:
    """SQLite transitions; ISO-8601 timestamps are compared by SQLite."""
    def __init__(self,db):
        self.db=db

    def cancel(self,student_id,reservation_id,now):
        db=self.db
        try:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute(
                "SELECT student_id,status FROM reservations WHERE id=?",
                (reservation_id,)
            ).fetchone()
            if row is None:
                raise ApiError(404,"not found")
            if row[0]!=student_id:
                raise ApiError(403,"not owner")
            if row[1] not in ("pending","approved"):
                raise ApiError(409,"not cancellable")
            changed=db.execute(
                "UPDATE reservations SET status='cancelled' "
                "WHERE id=? AND status=? AND status IN ('pending','approved') "
                "AND julianday(start_at)>julianday(?)",
                (reservation_id,row[1],now)
            )
            if changed.rowcount!=1:
                raise ApiError(409,"not cancellable")
            if row[1]=="approved":
                db.execute("DELETE FROM occupancies WHERE reservation_id=?",(reservation_id,))
            db.execute(
                "INSERT INTO reservation_history(reservation_id,status) "
                "VALUES(?,'cancelled')",(reservation_id,)
            )
            db.commit()
            return {"id":reservation_id,"status":"cancelled"}
        except Exception:
            db.rollback()
            raise

    def approve(self,reservation_id):
        db=self.db
        try:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute(
                "SELECT status FROM reservations WHERE id=?",(reservation_id,)
            ).fetchone()
            if row is None or row[0]!="pending":
                raise ApiError(409,"not approvable")
            changed=db.execute(
                "UPDATE reservations SET status='approved' "
                "WHERE id=? AND status='pending'",(reservation_id,)
            )
            if changed.rowcount!=1:
                raise ApiError(409,"not approvable")
            db.execute("INSERT INTO occupancies(reservation_id) VALUES(?)",(reservation_id,))
            db.execute(
                "INSERT INTO reservation_history(reservation_id,status) "
                "VALUES(?,'approved')",(reservation_id,)
            )
            db.commit()
            return {"id":reservation_id,"status":"approved"}
        except Exception:
            db.rollback()
            raise
