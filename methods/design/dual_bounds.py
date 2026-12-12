"""Integer-checked Lagrangian bounds and detour columns for the exact-volume model."""
import argparse
import csv
import json
import time
from decimal import Decimal
from pathlib import Path

import numpy as np

Q = 100                 # volume integers per unit
S = 100000              # rate integers per cash unit per unit of volume
CAP = 50*Q
CASH = Q*S


def scaled(text, scale):
    z=Decimal(text)*scale
    if z!=z.to_integral_value() or z<0:raise ValueError(f'Cannot represent {text} with factor {scale}')
    return int(z)


class Problem:
    def __init__(self, path):
        def read(fname):
            with (path/fname).open() as f:return list(csv.DictReader(f))
        offices=sorted(read('offices.csv'),key=lambda r:int(r['office_id'])); n=self.n=len(offices)
        if [int(r['office_id']) for r in offices]!=list(range(n)) or n<3:raise ValueError('Expected >=3 consecutively numbered offices')
        self.F=np.array([scaled(r['transfer_price'],S) for r in offices],np.int64)
        self.W=np.array([scaled(r['transfer_max'],Q) for r in offices],np.int64)
        self.D=d=np.zeros((n,n),np.int64); self.P=P=np.zeros_like(d)
        for r in read('reqs.csv'):d[int(r['src']),int(r['dst'])]+=scaled(r['volume'],Q)
        for r in read('distance_matrix.csv'):P[int(r['src']),int(r['dst'])]=scaled(r['price'],S//50)
        if (d.diagonal()!=0).any() or (P[~np.eye(n,dtype=bool)]<=0).any():raise ValueError('Expected complete positive directed distance matrix and off-diagonal demand')
        self.full=d//CAP*CAP;self.tail=d%CAP;self.ceiling=(d+CAP-1)//CAP*CAP
        self.direct=int((self.ceiling*P).sum())

    def knapsack_price(self):
        mask=self.D>0;tail=np.where(self.tail>0,self.tail,CAP)[mask];pm=self.P[mask]
        # Full trucks have per-unit saving pm, the last load pm*CAP/tail.
        values=np.r_[pm*CAP/tail,pm];weights=np.r_[tail,(self.D[mask]-tail)]
        order=np.argsort(-values,kind='stable');cumulative=np.cumsum(weights[order]);budget=int(self.W.sum())
        j=int(np.searchsorted(cumulative,budget,side='left'));return float(values[order[j]]) if j<len(order) else 0.

    def evaluate(self,u,tax,*,columns=False):
        if u.dtype!=np.int64 or u.shape!=self.P.shape or np.any(u<0) or np.any(u>self.P):raise ValueError('Invalid directed unit prices')
        if tax.dtype!=np.int64 or tax.shape!=self.W.shape or np.any(tax<0):raise ValueError('Invalid hub taxes')
        n=self.n;H=self.F+tax
        # All pairwise distances are bounded above by a direct arc. This also
        # bounds the integers in each candidate subtotal before taking a minimum.
        mx=2*int(self.P.max())+int(self.F.max())+int(tax.max())+1
        if mx*(int(self.D.sum())+int(self.W.sum())+int(self.ceiling.sum())+2)>=2**62:
            raise OverflowError('Certificate outside safe integer arithmetic range')
        dist=u.copy();np.fill_diagonal(dist,0);nxt=np.tile(np.arange(n,dtype=np.int32),(n,1))
        # If every transfer costs more than any unit arc cost, no suffix needs
        # a transfer. Otherwise price all suffixes, not a heuristic path list.
        if H.min()<u.max():
            for k in range(n):
                alt=dist[:,k,None]+H[k]+dist[k,None,:];improve=alt<dist
                if improve.any():
                    nxt=np.where(improve,nxt[:,k,None],nxt);dist=np.minimum(alt,dist)
        indirect=np.full((n,n),mx,np.int64);via=np.full((n,n),-1,np.int32)
        for h in range(n):
            alt=u[:,h,None]+H[h]+dist[h,None,:];alt[h,:]=mx;alt[:,h]=mx
            improve=alt<indirect;indirect[improve]=alt[improve];via[improve]=h
        # Three sufficient direct quantities, even though the problem permits
        # arbitrary real-valued splits. Cost is in 1/CASH units.
        qdir=self.D.copy();value=self.D*u+(self.P-u)*self.ceiling
        alt=self.full*self.P+self.tail*indirect;take=alt<value
        qdir[take]=self.full[take];value=np.minimum(value,alt)
        alt=self.D*indirect;take=alt<value;qdir[take]=0;value=np.minimum(value,alt)
        bound=int(value.sum())-int(tax@self.W)
        s,t=np.nonzero(qdir<self.D);q=self.D[s,t]-qdir[s,t];here=via[s,t]
        ge=qdir-(qdir+CAP-1)//CAP*CAP;gh=-self.W.copy();paths=[]
        # Paths may include a return to the source in the suffix. This walk
        # relaxation is safe for a LOWER bound. Never export such a column.
        if columns:
            for a,h,b in zip(s,here,t):
                p=[int(a),int(h)];v=int(h)
                while v!=b:
                    v=int(nxt[v,b]);p.append(v)
                if len(set(p))==len(p):paths.append(tuple(p))
        np.add.at(ge,(s,here),q);np.add.at(gh,here,q)
        for _ in range(n):
            if not len(q):break
            dest=nxt[here,t];np.add.at(ge,(here,dest),q);more=dest!=t;here=dest[more];t=t[more];q=q[more]
            np.add.at(gh,here,q)
        if len(q):raise ValueError('Invalid suffix reconstruction')
        return bound,ge,gh,paths

    def optimize(self,iters,pools,seed):
        # Floats choose multipliers only. Every reported bound is evaluated
        # from quantized, feasible multipliers with integer operations.
        rng=np.random.default_rng(seed); P=self.P;lam=self.knapsack_price();scale=max(float(np.median(P)),lam,1.)
        u=np.where(self.tail>0,0,P).astype(float);v=np.maximum(0,lam-self.F)
        target=self.tail>0;age=np.full(P.shape,float(CAP)**2);ah=self.W.astype(float)**2+1
        best=None;per={};start=time.monotonic()
        for i in range(iters):
            U=np.minimum(P,np.maximum(0,np.rint(u).astype(np.int64)));V=np.maximum(0,np.rint(v).astype(np.int64))
            val,e,h,_=self.evaluate(U,V)
            if best is None or val>best[0]:best=(val,U,V,i)
            seg=(i*pools)//iters
            if seg not in per or val>per[seg][0]:per[seg]=(val,U,V)
            # Componentwise projected supergradient ascent. Sustained congestion
            # increases a unit price; underfilled direct trips reduce it.
            if i==0:
                u=np.where(target,P*rng.uniform(0,.06,P.shape),P);v=v*rng.uniform(.95,1.05,v.shape)
            ef=e.astype(float);hf=h.astype(float);age+=ef*ef;ah+=hf*hf
            u=np.where(target,np.clip(u+.24*P*ef/np.sqrt(age),0,P),P)
            v=np.clip(v+.32*scale*hf/np.sqrt(ah),0,16*scale+float(P.max()))
        paths=set()
        for _,U,V in per.values():paths.update(self.evaluate(U,V,columns=True)[3])
        return best,paths,dict(steps=iters,best_step=best[3],bound_exact_integer=best[0],cash_scale=CASH,lower_bound=best[0]/CASH,
                               candidate_paths=len(paths),dual_seconds=round(time.monotonic()-start,3))


def augment(instance,base,iters,pools,seed,certificate):
    inst=Problem(instance);best,new,info=inst.optimize(iters,pools,seed)
    merged=sorted(set(base)|new);info['added_paths']=len(merged)-len(base)
    np.savez_compressed(certificate,unit_rate=best[1],hub_tax=best[2],bound=np.int64(best[0]),scale=np.int64(CASH))
    return merged,info


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--instance',required=True,type=Path);p.add_argument('--certificate',required=True,type=Path)
    p.add_argument('--check',action='store_true');p.add_argument('--steps',type=int,default=80);p.add_argument('--pools',type=int,default=4);p.add_argument('--seed',type=int,default=412)
    a=p.parse_args();inst=Problem(a.instance)
    if a.check:
        with np.load(a.certificate,allow_pickle=False) as z:
            exact,*_=inst.evaluate(z['unit_rate'],z['hub_tax']);ok=exact==int(z['bound']) and int(z['scale'])==CASH
        if not ok:raise ValueError('Certificate value mismatch')
        print(json.dumps(dict(verified=True,bound_integer=exact,scale=CASH,lower_bound=exact/CASH)))
    else:
        if a.certificate.exists() or min(a.steps,a.pools)<1:p.error('Need new certificate and positive budgets')
        a.certificate.parent.mkdir(parents=True,exist_ok=True);_,info=augment(a.instance,[],a.steps,a.pools,a.seed,a.certificate);print(json.dumps(info))
if __name__=='__main__':main()
