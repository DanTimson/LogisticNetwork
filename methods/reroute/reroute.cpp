// From-raw constructive and local search for the logistics network contest.
// AI-assisted original work. No GVNS code, routes, or precomputed solver inputs.
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <map>
#include <numeric>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>
using namespace std;
namespace fs = std::filesystem;
using I = int64_t;
using Path = array<int,4>; // s, first hub or -1, second hub or -1, t
using Change = pair<Path,int>;
const int C = 5000;       // quantities in hundredths, capacity 50
const double INF = 1e90;

// The three course CSV inputs are numeric, with no quoted fields.
vector<array<string,3>> table(const fs::path& file, const string& header) {
    ifstream in(file); string line; getline(in,line);
    if (!line.empty() && line.back()=='\r') line.pop_back();
    if (line!=header) throw runtime_error("unexpected CSV header in " + file.string());
    vector<array<string,3>> rows;
    while (getline(in,line)) {
        if (line.empty() || line=="\r") continue;
        auto i=line.find(','), j=line.find(',',i+1);
        if (i==string::npos || j==string::npos) throw runtime_error("bad input row");
        rows.push_back({line.substr(0,i),line.substr(i+1,j-i-1),line.substr(j+1)});
    }
    return rows;
}
int readscaled(const string &x, int scale) {
    double d=stod(x)*scale;
    if (d<0 || d>numeric_limits<int>::max() || fabs(d-round(d))>1e-5)
        throw runtime_error("value not representable at corpus precision: "+x);
    return int(lround(d));
}
int trips(int q) { return (q+C-1)/C; }
int tail(int q) { return (q-1)%C+1; } // q > 0
Path direct(int s,int t) { return {s,-1,-1,t}; }

struct Solver {
    int n=0;
    vector<int> price,hubFee,cap,demand,load,spare,transit,directFlow;
    vector<double> toll,hubToll;
    map<Path,int> flow;
    vector<set<Path>> users,through;
    vector<Change> log;
    I obj=0;               // cash scaled by 100,000 (milli-price * centi-volume)
    double lambda=0;
    uint64_t rng;
    int wins=0, repairWins=0, trimWins=0;
    static constexpr array<int,6> bands={100,300,600,1200,2500,5000};
    vector<array<double,6>> releasePrice;

    int edge(int i,int j) const { return i*n+j; }
    template<class F> void legs(const Path& p, F f) const {
        int v=p[0];
        for (int j=1;j<=2;j++) if(p[j]>=0) {f(edge(v,p[j])); v=p[j];}
        f(edge(v,p[3]));
    }
    explicit Solver(const fs::path& dir, uint64_t seed):rng(seed+0x9e3779b97f4a7c15ULL) {
        auto off=table(dir/"offices.csv","office_id,transfer_price,transfer_max");
        n=int(off.size()); if(n<2) throw runtime_error("missing offices");
        hubFee.assign(n,0); cap.assign(n,0);
        for (const auto& r:off) {
            int v=stoi(r[0]); hubFee.at(v)=readscaled(r[1],1000); cap.at(v)=readscaled(r[2],100);
        }
        price.assign(n*n,0); demand.assign(n*n,0);
        auto idx=[&](const auto& r){int s=stoi(r[0]),t=stoi(r[1]);
            if(min(s,t)<0 || max(s,t)>=n || s==t) throw runtime_error("bad endpoints");
            return edge(s,t);};
        for(const auto& r:table(dir/"distance_matrix.csv","src,dst,price")) price[idx(r)]=readscaled(r[2],1000);
        for(const auto& r:table(dir/"reqs.csv","src,dst,volume")) demand[idx(r)]+=readscaled(r[2],100);
        for(int e=0;e<n*n;e++) if(e/n!=e%n && price[e]<=0) throw runtime_error("expected complete positive cost matrix");
        // A cap-only relaxation: how valuable is the last unit of the total
        // transshipment budget if we just remove the most expensive direct trucks?
        vector<pair<double,int>> tails;
        for(int e=0;e<n*n;e++) if(int q=demand[e]) {
            int r=tail(q); tails.emplace_back(price[e]*100./r,r);
            if(q>r) tails.emplace_back(price[e]*100./C,q-r);
        }
        sort(tails.rbegin(),tails.rend());
        I budget=accumulate(cap.begin(),cap.end(),I(0));
        for(auto [rate,q]:tails) {lambda=rate;budget-=q;if(budget<=0) break;}
        load.assign(n*n,0); spare.assign(n*n,0); directFlow.assign(n*n,0); transit.assign(n,0);
        toll.assign(n*n,0.); hubToll.assign(n,0.); users.resize(n*n); through.resize(n);
        releasePrice.resize(n); for(auto& a:releasePrice) a.fill(INF);
        for(int e=0;e<n*n;e++) {refreshEdge(e); if(demand[e]) change(direct(e/n,e%n),demand[e]);}
        for(int v=0;v<n;v++) refreshHub(v);
    }
    double noise() { // SplitMix64; deterministic across scheduling and library RNG distributions
        uint64_t z=(rng+=0x9e3779b97f4a7c15ULL);
        z=(z^(z>>30))*0xbf58476d1ce4e5b9ULL; z=(z^(z>>27))*0x94d049bb133111ebULL;
        return (z^(z>>31)) * 0x1p-64;
    }
    void refreshHub(int v) {
        double u=cap[v] ? double(transit[v])/cap[v] : 1.;
        hubToll[v]=hubFee[v]+lambda*(.13+.08*u*u);
    }
    void refreshEdge(int e) {
        int q=load[e]; spare[e]=trips(q)*C-q;
        double threat=0;
        if(q>0 && directFlow[e]>0) {
            double rate=price[e]*100./tail(q);
            threat=max(0.,min(rate,2.4*lambda)-.65*lambda);
            if(q-directFlow[e]>=tail(q)) threat*=.28;
        }
        // Prefer short legs and do not fill an edge whose last truck we hope to retire.
        toll[e]=.06*(price[e]*100./C)+.9*threat;
    }
    void change(const Path& p,int dq) {
        int& here=flow[p]; bool fresh=(here==0); here+=dq;
        if(here<0) throw runtime_error("negative path volume");
        bool dead=(here==0);
        if(p[1]<0) directFlow[edge(p[0],p[3])]+=dq;
        legs(p,[&](int e){ int old=load[e];load[e]+=dq;
            obj+=I(100)*price[e]*(trips(load[e])-trips(old)); refreshEdge(e);
            if(fresh)users[e].insert(p); else if(dead)users[e].erase(p);
        });
        for(int j=1;j<=2;j++) if(int h=p[j];h>=0){transit[h]+=dq; obj+=I(dq)*hubFee[h]; refreshHub(h);
            if(transit[h]<0 || transit[h]>cap[h]) throw runtime_error("transit out of bounds");
            if(fresh) through[h].insert(p); else if(dead) through[h].erase(p);
        }
        if(dead) flow.erase(p);
    }
    void post(const Path& p,int dq){change(p,dq);log.emplace_back(p,dq);}
    void undo(){for(auto it=log.rbegin();it!=log.rend();++it)change(it->first,-it->second); log.clear();}

    // Remove one particular intermediate hub from a path, leaving other hubs alone.
    struct Shortcut {Path p; int h, old1, old2, add;};
    Shortcut shortcut(Path p,int h) const {
        int prev=p[0],next=p[3];
        if(p[1]==h){if(p[2]>=0)next=p[2];p[1]=p[2];p[2]=-1;}
        else {prev=p[1];p[2]=-1;}
        return {p,h,edge(prev,h),edge(h,next),edge(prev,next)};
    }
    I bypassCost(const Shortcut& s,int q) const {
        return I(100)*(I(price[s.add])*(trips(load[s.add]+q)-trips(load[s.add]))
                     - I(price[s.old1])*(trips(load[s.old1])-trips(load[s.old1]-q))
                     - I(price[s.old2])*(trips(load[s.old2])-trips(load[s.old2]-q)))
                     - I(q)*hubFee[s.h];
    }
    // Refresh approximate prices for making space at nearly full hubs by
    // shortcutting existing paths. Actual space creation is always costed exactly.
    void estimateRelease() {
        for(int v=0;v<n;v++){
            auto& out=releasePrice[v];out.fill(INF);
            for(const auto& p:through[v]){auto sc=shortcut(p,v);int amount=flow.at(p);
                for(int i=0;i<6;i++){
                    int q=min(amount,bands[i]);
                    I c=bypassCost(sc,q);
                    // Sometimes the extra truck is needed even for a tiny
                    // shipment, but sending its whole path would save another truck.
                    c=min(c,bypassCost(sc,amount));
                    out[i]=min(out[i],max(0.,double(c)/q));
                }
            }
        }
    }
    static int band(int q){int i=0;while(i<5 && bands[i]<q)++i;return i;}
    bool release(int v,int need,int ban){
        for(int iter=0;need>0 && iter<16;iter++){
            double best=INF;Path victim{},dest{};int amount=0;
            for(const auto& p:through[v]){
                auto sc=shortcut(p,v); if(sc.add==ban) continue;
                int all=flow.at(p), a=min(need,all), b=min(all,spare[sc.add]);
                for(int q:{a,b,all}) if(q>0){I delta=bypassCost(sc,q);
                    double z=double(delta)/min(q,need);
                    if(z<best || (z==best && q>amount)) {best=z;victim=p;dest=sc.p;amount=q;}
                }
            }
            if(!amount) return false;
            post(victim,-amount);post(dest,amount);need-=amount;
        }
        return need<=0;
    }

    struct Pick {double rate=INF;Path path{};int q=0;I opening=0;};
    Pick pick(int s,int t,int need,int ban,bool repair,bool whole) const {
        Pick best;
        auto consider=[&](int a,int b,int e1,int e2,int e3,bool mayRelease){
            if(e1==ban || e2==ban || e3==ban) return;
            int lim=need, freeA=need;
            if(a>=0){freeA=cap[a]-transit[a];if(!mayRelease)lim=min(lim,freeA);else lim=min(lim,cap[a]);}
            if(b>=0)lim=min(lim,cap[b]-transit[b]);
            if(lim<=0 || (whole && lim<need))return;
            double penalty=toll[e1]+(e2>=0?toll[e2]:0)+(e3>=0?toll[e3]:0)
                      +(a>=0?hubToll[a]:0)+(b>=0?hubToll[b]:0);
            int choices[5]={lim,spare[e1],e2>=0?spare[e2]:0,e3>=0?spare[e3]:0,freeA};
            for(int j=0;j<(whole?1:5);j++){
                int q=choices[j];if(j>0 && (q<=0 || q>=lim))continue;
                I bill=I(100)*(I(price[e1])*(q>spare[e1])
                         +(e2>=0?I(price[e2])*(q>spare[e2]):0)
                         +(e3>=0?I(price[e3])*(q>spare[e3]):0));
                double rate=double(bill)/q + penalty;
                if(q>freeA)rate+=releasePrice[a][band(q-freeA)]*(q-freeA)/q;
                // Prefer fewer pieces when costs are otherwise close.
                rate+=.004*lambda*(1.-double(q)/need);
                if(rate<best.rate || (rate==best.rate && q>best.q))best={rate,{s,a,b,t},q,bill};
            }
        };
        consider(-1,-1,edge(s,t),-1,-1,false);
        for(int a=0;a<n;a++)if(a!=s && a!=t)consider(a,-1,edge(s,a),edge(a,t),-1,repair);
        // If a whole, reasonably cheap one-hop placement exists, save work.
        if(best.q==need && best.opening==0 && best.rate<.9*lambda) return best;
        // Enumerate all first hubs with up to 8 good final hubs. Their ranking
        // is dynamic: use actual spare seats, remaining transit, and edge tolls.
        vector<pair<double,int>> last;
        for(int b=0;b<n;b++)if(b!=s && b!=t && edge(b,t)!=ban) {
            int q=min(need,cap[b]-transit[b]); if(q<=0 || (whole && q<need))continue;
            int e=edge(b,t);
            double z=hubToll[b]+toll[e]+price[edge(s,b)]*.025*100./C;
            if(spare[e]<q) z+=min(price[e]*100./q,spare[e]>0?lambda*double(q-spare[e])/q:INF);
            last.emplace_back(z,b);
        }
        if(last.size()>8){nth_element(last.begin(),last.begin()+8,last.end());last.resize(8);}sort(last.begin(),last.end());
        for(int a=0;a<n;a++)if(a!=s && a!=t && cap[a]>transit[a] && edge(s,a)!=ban)
            for(auto [unused,b]:last)if(a!=b)consider(a,b,edge(s,a),edge(a,b),edge(b,t),false);
        return best;
    }
    bool pack(int s,int t,int q,int ban,bool repair){
        for(int i=0;q>0 && i<16;i++){
            auto m=pick(s,t,q,ban,repair,i==15);if(!m.q)return false;
            int a=m.path[1];
            if(a>=0 && cap[a]-transit[a]<m.q)
                if(!release(a,m.q-(cap[a]-transit[a]),ban))return false;
            post(m.path,m.q);q-=m.q;
        }
        return q==0;
    }
    bool cut(int e,bool repair){
        if(load[e]==0)return false;
        int left=tail(load[e]); I before=obj;
        vector<pair<double,Path>> victims;
        for(const auto& p:users[e]){
            int q=min(flow.at(p),left);
            // Prefer a part that can bypass this edge without a new truck.
            // Exclude the savings of removing the targeted truck in this ranking.
            double rank=lambda*.72;
            for(int j=1;j<=2;j++) if(p[j]>=0){auto sc=shortcut(p,p[j]);
                if(sc.old1==e || sc.old2==e){I delta=bypassCost(sc,q);
                    if(q==left)delta+=I(100)*price[e];
                    rank=min(rank-.001,double(delta)/q);
                }
            }
            victims.emplace_back(rank,p);
        }
        sort(victims.begin(),victims.end());
        map<pair<int,int>,int> amounts;
        for(const auto& item:victims){const auto& p=item.second;
            int q=min(left,flow.at(p));post(p,-q);amounts[{p[0],p[3]}]+=q;left-=q;if(!left)break;
        }
        if(left)throw runtime_error("edge/user accounting mismatch");
        vector<pair<int,pair<int,int>>> order;
        for(auto [k,q]:amounts)order.emplace_back(-q,k);
        sort(order.begin(),order.end());
        for(auto [minusq,k]:order)if(!pack(k.first,k.second,-minusq,e,repair)){undo();return false;}
        if(obj>=before){undo();return false;}
        log.clear(); ++wins; repairWins+=repair;return true;
    }
    void trim(){
        vector<Path> paths;
        for(const auto& [p,q]:flow)if(p[1]>=0)paths.push_back(p);
        for(const auto& p:paths){auto it=flow.find(p);if(it==flow.end())continue;
            I best=0;Path dest{};int amount=0;
            for(int j=1;j<=2;j++)if(p[j]>=0){auto sc=shortcut(p,p[j]);
                for(int q:{it->second,min(it->second,spare[sc.add])})if(q>0){I delta=bypassCost(sc,q);
                    if(delta<best){best=delta;dest=sc.p;amount=q;}
                }
            }
            if(amount){change(p,-amount);change(dest,amount);++trimWins;}
        }
    }
    void sweep(int round){
        vector<pair<double,int>> order;
        for(int e=0;e<n*n;e++)if(load[e]>0){double v=price[e]*100./tail(load[e]);
            if(round>0)v*=.84+.32*noise();
            order.emplace_back(-v,e);
        }
        sort(order.begin(),order.end());
        for(size_t i=0;i<order.size();i++){
            if(round>0 && i%256==0)estimateRelease();
            int e=order[i].second;if(load[e]==0)continue;
            if(!cut(e,false) && round>0 && -order[i].first>=.50*lambda)cut(e,true);
        }
        trim();
    }
    void write(const fs::path& out) const {
        ofstream f(out);f.exceptions(ios::badbit|ios::failbit);
        f<<"src,dst,volume,path_nodes\n";
        for(auto [p,q]:flow){f<<p[0]<<','<<p[3]<<','<<q/100<<'.'<<setw(2)<<setfill('0')<<q%100<<",\"["<<p[0];
            for(int j=1;j<=2;j++)if(p[j]>=0)f<<", "<<p[j];
            f<<", "<<p[3]<<"]\"\n";
        }
        f.close();
    }
};
int main(int argc,char** argv){
    try{
        if(argc!=5){cerr<<"usage: reroute INSTANCE_DIR OUT.csv SEED ROUNDS\n";return 2;}
        uint64_t seed=stoull(argv[3]);int rounds=stoi(argv[4]);
        if(rounds<0)throw runtime_error("ROUNDS must be nonnegative");
        Solver s(argv[1],seed);I start=s.obj,construct=0;
        for(int i=0;i<=rounds;i++){s.sweep(i);if(i==0)construct=s.obj;}
        s.write(argv[2]);
        cout<<fixed<<setprecision(5)<<"{\"seed\":"<<seed<<",\"rounds\":"<<rounds
            <<",\"direct_cost\":"<<start/1e5<<",\"construct_cost\":"<<construct/1e5
            <<",\"cost\":"<<s.obj/1e5<<",\"cuts\":"<<s.wins<<",\"repaired_cuts\":"<<s.repairWins
            <<",\"shortcuts\":"<<s.trimWins<<",\"rows\":"<<s.flow.size()<<"}\n";
        return 0;
    } catch (const exception& e){cerr<<e.what()<<'\n';return 1;}
}
